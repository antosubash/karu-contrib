"""Measure latency, CPU profile, flush throughput, and concurrency stress of karu_contrib.analytics.

uv run python benchmarks/analytics_cpu.py
uv run python benchmarks/analytics_cpu.py --profile
uv run python benchmarks/analytics_cpu.py --stress
uv run python benchmarks/analytics_cpu.py --save before.json
uv run python benchmarks/analytics_cpu.py --compare before.json
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import io
import json
import pstats
import statistics
import tempfile
import time
import tracemalloc
from datetime import timedelta
from pathlib import Path
from typing import Any

from karu import Options, Routes, dates, services_of
from karu.crypt import generate_key
from karu.migrate import Migrator
from karu.routing import Router
from karu.testing import TestClient
from karu.web import Request, Response, html, json_response

from karu_contrib.analytics import (
    ANALYTICS_RECORDING,
    AnalyticsPackage,
    flush,
    operations_summary,
    overview_summary,
    pages_summary,
    track,
)
from karu_contrib.analytics.buffer import AnalyticsBuffer, OperationEvent, PageVisitEvent

_UA_DESKTOP = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
_UA_BOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


def _routes(router: Router) -> None:
    async def article(request: Request) -> Response:
        slug = request.path_params.get("slug", "hello")
        return html(f"<h1>Article {slug}</h1>")

    async def api_items(_request: Request) -> Response:
        return json_response({"ok": True})

    async def inertia_page(_request: Request) -> Response:
        return json_response({"component": "Home", "props": {}}).with_header("X-Inertia", "true")

    async def broken(_request: Request) -> Response:
        return html("<h1>Error</h1>", status=500)

    router.get("/articles/{slug}", article).name("articles.show").shareable()
    router.get("/api/items", api_items).name("api.items")
    router.get("/app", inertia_page).name("app.index")
    router.get("/broken", broken).name("broken")


def _env_for(
    db_url: str, *, app_env: str = "local", analytics_enabled: str = "true"
) -> dict[str, str]:
    return {
        "APP_ENV": app_env,
        "APP_DEBUG": "false",
        "APP_KEY": generate_key(),
        "DB_URL": db_url,
        "ANALYTICS_ENABLED": analytics_enabled,
    }


async def _measure_get(
    client: TestClient,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    warmup: int,
    iterations: int,
) -> dict[str, float]:
    for _ in range(warmup):
        (await client.get(path, headers=headers)).assert_ok()

    samples_ms: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        (await client.get(path, headers=headers)).assert_ok()
        samples_ms.append((time.perf_counter() - t0) * 1000.0)

    samples_ms.sort()
    p50 = statistics.median(samples_ms)
    p95 = samples_ms[int(len(samples_ms) * 0.95)]
    p99 = samples_ms[min(len(samples_ms) - 1, int(len(samples_ms) * 0.99))]
    mean = statistics.fmean(samples_ms)
    return {
        "mean_ms": round(mean, 3),
        "p50_ms": round(p50, 3),
        "p95_ms": round(p95, 3),
        "p99_ms": round(p99, 3),
        "rps": round(1000.0 / mean, 1) if mean > 0 else 0.0,
    }


def _print_profile(label: str, pr: cProfile.Profile, top: int = 20) -> None:
    buf = io.StringIO()
    pstats.Stats(pr, stream=buf).sort_stats("cumulative").print_stats(top)
    print(f"\n--- cProfile ({label}, top {top} by cumulative time) ---")
    print(buf.getvalue())


async def run_benchmarks(
    *, warmup: int, iterations: int, db_url: str | None, profile: bool
) -> dict[str, dict[str, float]]:
    results: dict[str, dict[str, float]] = {}
    page_headers = {
        "User-Agent": _UA_DESKTOP,
        "Referer": "https://news.ycombinator.com/item?id=42",
        "Accept-Language": "en-US,en;q=0.9",
    }
    page_url = "/articles/hello?utm_source=newsletter&utm_medium=email&utm_campaign=launch"

    with tempfile.TemporaryDirectory() as tmp:
        url = db_url or f"sqlite+aiosqlite:///{Path(tmp) / 'analytics_bench.db'}"

        # 1. Baseline without AnalyticsPackage
        opts_base = Options(routes=Routes(web=_routes))
        async with TestClient(opts_base, env=_env_for(url)) as client:
            results["baseline_no_analytics"] = await _measure_get(
                client, page_url, headers=page_headers, warmup=warmup, iterations=iterations
            )

        # 2. AnalyticsPackage disabled via ANALYTICS_ENABLED=false
        opts_an = Options(routes=Routes(web=_routes), packages=(AnalyticsPackage(),))
        async with TestClient(opts_an, env=_env_for(url, analytics_enabled="false")) as client:
            results["analytics_disabled"] = await _measure_get(
                client, page_url, headers=page_headers, warmup=warmup, iterations=iterations
            )

        # 3-9. AnalyticsPackage enabled
        async with TestClient(opts_an, env=_env_for(url)) as client:
            await Migrator(client.app.db, client.app.migrations).run()

            # 3. Paused (analytics.recording=False)
            await client.app.settings.set(ANALYTICS_RECORDING, False)
            client.app.settings.flush_cache()
            results["analytics_paused"] = await _measure_get(
                client, page_url, headers=page_headers, warmup=warmup, iterations=iterations
            )

            # 4. Hot-path page visit (recording=True, buffered in memory)
            await client.app.settings.set(ANALYTICS_RECORDING, True)
            client.app.settings.flush_cache()
            if profile:
                pr = cProfile.Profile()
                pr.enable()
                results["analytics_page_visit"] = await _measure_get(
                    client, page_url, headers=page_headers, warmup=warmup, iterations=iterations
                )
                pr.disable()
                _print_profile("analytics_page_visit", pr)
            else:
                results["analytics_page_visit"] = await _measure_get(
                    client, page_url, headers=page_headers, warmup=warmup, iterations=iterations
                )

            # 5. Hot-path JSON API operation (no page visit)
            results["analytics_api_op"] = await _measure_get(
                client,
                "/api/items",
                headers={"User-Agent": _UA_DESKTOP},
                warmup=warmup,
                iterations=iterations,
            )

            # 6. Hot-path bot request (filtered from page visits)
            results["analytics_bot_filtered"] = await _measure_get(
                client,
                page_url,
                headers={"User-Agent": _UA_BOT},
                warmup=warmup,
                iterations=iterations,
            )

            # 7. Batch flush of 500 distinct page visits + 500 distinct operations
            async with client.app.scope():
                await flush()
                buf = services_of(AnalyticsBuffer)
                base_ts = dates.now()
                for i in range(500):
                    ts = base_ts - timedelta(minutes=i % 120)
                    buf.enqueue_page(
                        PageVisitEvent(
                            occurred_at=ts,
                            path=f"/articles/post-{i % 50}",
                            route="/articles/{slug}",
                            visitor_hash=f"v-{i:04d}",
                            duration_ms=float(10 + (i % 40)),
                            referrer=f"ref-{i % 10}.example.com",
                            utm_source=f"src-{i % 5}",
                            utm_medium="email",
                            utm_campaign=f"camp-{i % 4}",
                            device="Desktop" if i % 2 == 0 else "Mobile",
                            browser="Chrome" if i % 2 == 0 else "Safari",
                            os_name="macOS" if i % 2 == 0 else "iOS",
                            locale="en-us" if i % 3 else "de-at",
                        )
                    )
                    buf.enqueue_operation(
                        OperationEvent(
                            occurred_at=ts,
                            category=("http", "job", "schedule", "workflow", "custom")[i % 5],
                            name=f"op.{i % 40}",
                            is_error=(i % 20 == 0),
                            value=float(5 + (i % 100)),
                        )
                    )
                t0 = time.perf_counter()
                written = await flush()
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                results["flush_1000_mixed_events"] = {
                    "mean_ms": round(elapsed_ms, 3),
                    "p50_ms": round(elapsed_ms, 3),
                    "p95_ms": round(elapsed_ms, 3),
                    "p99_ms": round(elapsed_ms, 3),
                    "rps": round((written / elapsed_ms) * 1000.0, 1) if elapsed_ms > 0 else 0.0,
                }

                # 8. Max-buffer flush (2000 pages + 2000 ops = 4000 events -> chunked upserts)
                for i in range(2000):
                    ts = base_ts - timedelta(hours=i % 48)
                    buf.enqueue_page(
                        PageVisitEvent(
                            occurred_at=ts,
                            path=f"/articles/bulk-{i % 200}",
                            route="/articles/{slug}",
                            visitor_hash=f"bulk-v-{i:05d}",
                            duration_ms=float(8 + (i % 50)),
                            referrer=f"site-{i % 25}.example.com",
                            utm_source=f"s-{i % 10}",
                            utm_medium="organic",
                            utm_campaign=f"c-{i % 10}",
                            device="Desktop",
                            browser="Chrome",
                            os_name="Linux",
                            locale="en-us",
                        )
                    )
                    buf.enqueue_operation(
                        OperationEvent(
                            occurred_at=ts,
                            category="custom",
                            name=f"bulk.op.{i % 100}",
                            is_error=(i % 50 == 0),
                            value=float(i % 200),
                        )
                    )
                t0 = time.perf_counter()
                written_max = await flush()
                max_ms = (time.perf_counter() - t0) * 1000.0
                results["flush_4000_max_buffer"] = {
                    "mean_ms": round(max_ms, 3),
                    "p50_ms": round(max_ms, 3),
                    "p95_ms": round(max_ms, 3),
                    "p99_ms": round(max_ms, 3),
                    "rps": round((written_max / max_ms) * 1000.0, 1) if max_ms > 0 else 0.0,
                }

            # 9. Dashboard UI render latency against populated rollups
            results["ui_overview_7d"] = await _measure_get(
                client, "/analytics?window=7d", warmup=5, iterations=30
            )
            results["ui_pages_7d"] = await _measure_get(
                client, "/analytics/pages?window=7d", warmup=5, iterations=30
            )
            results["ui_operations_7d"] = await _measure_get(
                client, "/analytics/operations?window=7d", warmup=5, iterations=30
            )

    return results


async def run_stress(
    *, concurrency: int = 30, waves: int = 10, db_url: str | None = None
) -> dict[str, Any]:
    """Run concurrent mixed traffic + concurrent flushes + buffer saturation stress test."""
    with tempfile.TemporaryDirectory() as tmp:
        url = db_url or f"sqlite+aiosqlite:///{Path(tmp) / 'analytics_stress.db'}"
        opts = Options(routes=Routes(web=_routes), packages=(AnalyticsPackage(max_buffer=2000),))

        tracemalloc.start()
        snap_before = tracemalloc.take_snapshot()

        async with TestClient(opts, env=_env_for(url)) as client:
            await Migrator(client.app.db, client.app.migrations).run()

            t0 = time.perf_counter()
            total_requests = 0
            errors = 0

            async def _one(idx: int) -> None:
                nonlocal total_requests, errors
                total_requests += 1
                try:
                    kind = idx % 5
                    if kind == 0:
                        (
                            await client.get(
                                f"/articles/s-{idx % 20}?utm_source=stress&utm_medium=load",
                                headers={
                                    "User-Agent": _UA_DESKTOP,
                                    "Referer": "https://hn.example.com/item",
                                },
                            )
                        ).assert_ok()
                    elif kind == 1:
                        (
                            await client.get(
                                "/app",
                                headers={"User-Agent": _UA_MOBILE, "X-Inertia": "true"},
                            )
                        ).assert_ok()
                    elif kind == 2:
                        (await client.get("/api/items")).assert_ok()
                    elif kind == 3:
                        (await client.get("/broken")).assert_status(500)
                    else:
                        async with client.app.scope():
                            await track(f"stress.op.{idx % 10}", value=float(idx % 50))
                except Exception:
                    errors += 1

            for wave in range(waves):
                tasks = [_one(wave * concurrency + i) for i in range(concurrency)]

                async def _bg_flush() -> None:
                    async with client.app.scope():
                        await flush()

                # Fire concurrent flushes right alongside live traffic
                await asyncio.gather(*tasks, _bg_flush(), _bg_flush())

            async with client.app.scope():
                await flush()
                ov = await overview_summary("24h")
                pg = await pages_summary("24h")
                op = await operations_summary("24h")
                buf = services_of(AnalyticsBuffer)
                dropped = buf.dropped

            elapsed_s = time.perf_counter() - t0
            _, peak_bytes = tracemalloc.get_traced_memory()
            snap_after = tracemalloc.take_snapshot()
            tracemalloc.stop()

            top_diff = snap_after.compare_to(snap_before, "lineno")
            growth_kb = sum(stat.size_diff for stat in top_diff if stat.size_diff > 0) / 1024.0

        # Saturation stress: max_buffer=100 under 400 burst events -> zero crashes, exact drops
        opts_small = Options(
            routes=Routes(web=_routes),
            packages=(AnalyticsPackage(max_buffer=100),),
        )
        async with (
            TestClient(opts_small, env=_env_for(url)) as small_client,
            small_client.app.scope(),
        ):
            for i in range(400):
                await track(f"burst.{i}")
            small_buf = services_of(AnalyticsBuffer)
            sat_pending = small_buf.pending_count
            sat_dropped = small_buf.dropped
            await flush()

        return {
            "total_requests": total_requests,
            "concurrency": concurrency,
            "waves": waves,
            "errors": errors,
            "dropped_under_normal_load": dropped,
            "elapsed_s": round(elapsed_s, 3),
            "throughput_rps": round(total_requests / elapsed_s, 1) if elapsed_s > 0 else 0.0,
            "recorded_page_views": ov.page_views,
            "recorded_unique_visitors": ov.unique_visitors,
            "recorded_operations": ov.total_operations,
            "recorded_op_errors": ov.operation_errors,
            "top_pages_count": len(pg.top_pages),
            "categories_count": len(op.categories),
            "peak_memory_mb": round(peak_bytes / (1024 * 1024), 2),
            "memory_growth_kb": round(growth_kb, 1),
            "saturation_pending_at_cap": sat_pending,
            "saturation_dropped_gracefully": sat_dropped,
        }


def _print_table(results: dict[str, dict[str, float]], baseline: dict[str, Any] | None) -> None:
    header = f"{'Scenario':<28} {'mean ms':>9} {'p50 ms':>9} {'p95 ms':>9} {'p99 ms':>9} {'rps':>9}"
    if baseline is not None:
        header += f" {'delta':>9}"
    print(header)
    print("-" * len(header))
    for name, metrics in results.items():
        row = (
            f"{name:<28} {metrics['mean_ms']:>9.3f} {metrics['p50_ms']:>9.3f} "
            f"{metrics['p95_ms']:>9.3f} {metrics['p99_ms']:>9.3f} {metrics['rps']:>9.1f}"
        )
        if baseline is not None and name in baseline:
            prev = baseline[name]["mean_ms"]
            pct = ((metrics["mean_ms"] - prev) / prev) * 100.0 if prev > 0 else 0.0
            row += f" {pct:>+8.1f}%"
        print(row)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark and stress-test karu_contrib.analytics")
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--db-url", type=str, default=None)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--save", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    args = parser.parse_args()

    results = asyncio.run(
        run_benchmarks(
            warmup=args.warmup,
            iterations=args.iterations,
            db_url=args.db_url,
            profile=args.profile,
        )
    )
    baseline = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
    _print_table(results, baseline)

    if args.save is not None:
        args.save.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nSaved benchmark snapshot to {args.save}")

    if args.stress:
        print("\n--- Concurrency & Saturation Stress Test ---")
        stress = asyncio.run(run_stress(db_url=args.db_url))
        for k, v in stress.items():
            print(f"  {k}: {v}")
        assert stress["errors"] == 0, f"Stress test had errors: {stress}"
        assert stress["saturation_pending_at_cap"] == 100
        assert stress["saturation_dropped_gracefully"] == 300


if __name__ == "__main__":
    main()
