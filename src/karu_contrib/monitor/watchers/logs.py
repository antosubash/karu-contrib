"""Structured log watcher wrapping the App's per-App structlog logger."""

from __future__ import annotations

from typing import Any

from karu_contrib.monitor.privacy import family_hash_of
from karu_contrib.monitor.recorder import PendingEntry, ensure_batch, is_recording_paused

__all__ = ["wrap_logger"]

_CAPTURED_METHODS = frozenset({"warning", "error", "exception", "critical"})


class _MonitorLoggerProxy:
    """Thin proxy around a per-App structlog logger that buffers WARNING+ records."""

    __slots__ = ("_inner",)

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def _capture(self, level: str, event: Any, kw: dict[str, Any]) -> None:
        if is_recording_paused():
            return
        message = str(event)
        if message.startswith("monitor."):
            return
        batch = ensure_batch()
        if batch is None:
            return
        is_err = level in ("error", "exception", "critical")
        tags = [f"level:{level}"]
        if is_err:
            tags.append("error")
        batch.add(
            PendingEntry(
                type="log",
                summary=f"[{level.upper()}] {message}"[:500],
                status=level,
                family_hash=family_hash_of("log", level, message),
                tags=tags,
                is_error=is_err,
                content={"level": level, "message": message, "fields": dict(kw)},
            )
        )

    def warning(self, event: Any = None, *args: Any, **kw: Any) -> Any:
        self._capture("warning", event, kw)
        return self._inner.warning(event, *args, **kw)

    def error(self, event: Any = None, *args: Any, **kw: Any) -> Any:
        self._capture("error", event, kw)
        return self._inner.error(event, *args, **kw)

    def exception(self, event: Any = None, *args: Any, **kw: Any) -> Any:
        self._capture("exception", event, kw)
        return self._inner.exception(event, *args, **kw)

    def critical(self, event: Any = None, *args: Any, **kw: Any) -> Any:
        self._capture("critical", event, kw)
        return self._inner.critical(event, *args, **kw)

    def bind(self, **new_values: Any) -> _MonitorLoggerProxy:
        return _MonitorLoggerProxy(self._inner.bind(**new_values))

    def unbind(self, *keys: str) -> _MonitorLoggerProxy:
        return _MonitorLoggerProxy(self._inner.unbind(*keys))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def wrap_logger(logger: Any) -> Any:
    """``r.log_handler`` callback wrapping the App's logger to capture WARNING+ log lines."""
    return _MonitorLoggerProxy(logger)
