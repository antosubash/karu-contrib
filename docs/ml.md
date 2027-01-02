# karu-ml

Model serving spine for Karu applications — zero third-party ML runtime dependencies.

`karu-ml` provides the async serving infrastructure needed to load, verify, batch, and serve
machine-learning models safely inside a Karu app, leaving the choice of inference runtime
(ONNX Runtime, PyTorch, scikit-learn, llama.cpp, or custom Python) to your application.

## Features

- **`InferencePool`** — Bounded `ThreadPoolExecutor` pool with unified admission backpressure
  (`max_workers + max_queued` returning HTTP 503 `ModelOverloadedError`), per-call timeouts,
  non-blocking shutdown, and tracing spans via `karu.tracing`.
- **`MicroBatcher[In, Out]`** — Dynamic request coalescing with pre-dispatch eviction of
  cancelled/expired callers, post-dispatch shielding so one caller's cancellation never aborts
  a shared batch, per-item exception isolation, output length verification, and clean app-level
  context isolation.
- **`ModelRegistry` & `MLPackage`** — Explicit `background`, `eager`, and `lazy` load modes,
  process-role scoping via `groups` (`app.serving` / `KARU_ML_GROUPS`), readiness reporting
  (`"ok"` / `"loading"` / `"error"`), and reference-counted `ModelLease` draining on shutdown.
- **`stage_artifact` & `verify_onnx_external_data_paths`** — Safe artifact staging from Karu
  storage disks into private `0o600` temp files using `O_NOFOLLOW`, streaming SHA-256
  verification on the exact staged bytes, size caps, and disk allowlists.
- **`fake_ml` & `MLFake`** — Instance-scoped test double for recording and stubbing model
  predictions in Karu tests.

## Quick Start

```python
import karu
from karu_contrib.ml import MLPackage, ModelRegistry, ModelSpec

app = karu.App(
    karu.Options(
        packages=(
            MLPackage(
                models=(
                    ModelSpec(
                        name="sentiment",
                        loader=lambda: lambda text: {"label": "positive", "len": len(text)},
                        load_mode="eager",
                    ),
                ),
            ),
        ),
    )
)
```

Inside a request handler:

```python
registry = karu.services_of(ModelRegistry)
result = await registry.predict("sentiment", "Karu is fast")
```

## Micro-Batching (`batch_fn`)

Coalesce concurrent `predict()` calls into a single vectorized model call by supplying `batch_fn` alongside `batch_size` and `batch_wait_ms`:

```python
from collections.abc import Sequence
from karu_contrib.ml import ModelSpec


def run_batch(model: Any, items: Sequence[str]) -> Sequence[dict[str, Any]]:
    scores = model.predict_batch(list(items))
    return [{"score": float(s)} for s in scores]


ModelSpec(
    name="embedder",
    loader=load_embedder,
    batch_fn=run_batch,
    batch_size=8,
    batch_wait_ms=5.0,
)
```

`batch_fn` must return a sequence with the exact same length as `items` (otherwise `InferenceOutputMismatchError` is raised).

## Safe Artifact Staging (`stage_artifact`)

`stage_artifact` is an `async def` coroutine that returns a **synchronous** context manager (`StagedArtifact`) backed by a private `0o700` temp directory and `0o600` file, automatically cleaned up on exit:

```python
import karu
from karu_contrib.ml import stage_artifact


async def load_onnx_model() -> Any:
    disk = karu.require_app().storage.disk("models")
    with await stage_artifact(
        disk,
        "classifier/v1/model.onnx",
        expected_sha256="<64-char-hex-sha256>",
        max_bytes=256 * 1024 * 1024,  # default: 512 MiB
        allowed_disks=("models",),  # optional disk allowlist
        disk_name="models",  # required when allowed_disks is set
    ) as staged:
        return ort.InferenceSession(str(staged.path))
```

Note the syntax: `with await stage_artifact(...) as staged:` (not `async with`). Inside an active app scope, `karu.require_app().storage.disk("models")` (or `karu.storage.disk("models")` via the storage facade) resolves the configured disk.

`StagedArtifact` exposes:

- `staged.path` (`Path`) — path to the verified `0o600` staged file (also implements `os.PathLike`).
- `staged.sha256` (`str`) — verified lowercase 64-character hex SHA-256 digest of the staged bytes.
- `staged.size` (`int`) — exact size of the staged file in bytes.

## Model & Readiness Statuses

Inspect per-model and aggregate readiness via `registry.status(name)`, `registry.model_statuses()`, `registry.readiness_status()`, and `registry.readiness()`:

### `ModelStatus`

| Value | Meaning |
| --- | --- |
| `"unloaded"` | Not yet loaded — initial state for `load_mode="lazy"` models before their first `predict()`, or after shutdown/unload. |
| `"loading"` | Currently loading in the background (`load_mode="background"`) or on demand. |
| `"ok"` | Loaded and ready to serve predictions. |
| `"error"` | Loader raised an exception; `predict()` raises `ModelNotReadyError`. |
| `"skipped"` | Excluded for this process role via `groups` / `KARU_ML_GROUPS`. |

### `ReadinessStatus`

Aggregate readiness (`registry.readiness_status()`) follows priority `"error"` > `"loading"` > `"ok"`:

| Value | Meaning |
| --- | --- |
| `"ok"` | No model is `"error"` or `"loading"`. Lazy models in `"unloaded"` and role-excluded models in `"skipped"` still report aggregate `"ok"`. |
| `"loading"` | At least one model is `"loading"` and none is `"error"`. |
| `"error"` | At least one model failed to load (`"error"`). |

## Testing (`fake_ml`)

Use `fake_ml(client, overrides)` to stub model outputs (static values, sync/async callables, or exceptions) without loading real weights:

```python
from karu_contrib.ml import fake_ml

with fake_ml(client, {"sentiment": lambda text: {"label": "positive", "len": len(text)}}) as ml:
    res = await client.post("/classify", json={"text": "hello"})
    res.assert_ok()

    ml.assert_predicted("sentiment", times=1)
    ml.assert_not_predicted("embedder")

with fake_ml(client, {"sentiment": {"label": "neutral"}}) as ml:
    ml.assert_nothing_predicted()
```
