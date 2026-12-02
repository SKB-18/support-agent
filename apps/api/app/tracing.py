"""Tiny span tracer: nested spans with timings, attributes, and failure marking."""
import re
import time
from contextlib import contextmanager
from typing import Any

_PIN = re.compile(r"(?i)(pin\D{0,12})\d{4}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def redact(text: str) -> str:
    """Mask PINs and emails (used for logs and stored traces)."""
    return _EMAIL.sub("***@***", _PIN.sub(r"\1****", text))


def redact_obj(o: Any) -> Any:
    if isinstance(o, str):
        return redact(o)
    if isinstance(o, list):
        return [redact_obj(x) for x in o]
    if isinstance(o, dict):
        return {k: ("****" if k == "pin" else redact_obj(v)) for k, v in o.items()}
    return o


class Span:
    def __init__(self, name: str, parent: str | None, t0: float, attrs: dict):
        self.name, self.parent, self.t0 = name, parent, t0
        self.start_ms = 0.0
        self.duration_ms = 0.0
        self.status = "ok"
        self.error: str | None = None
        self.attrs = attrs

    def set(self, **kw):
        self.attrs.update(kw)

    def to_dict(self) -> dict:
        return {"name": self.name, "parent": self.parent, "start_ms": round(self.start_ms, 1),
                "duration_ms": round(self.duration_ms, 1), "status": self.status,
                "error": self.error, "attrs": self.attrs}


class Tracer:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.spans: list[Span] = []
        self._stack: list[str] = []

    @contextmanager
    def span(self, name: str, **attrs):
        sp = Span(name, self._stack[-1] if self._stack else None, time.perf_counter(), attrs)
        sp.start_ms = (sp.t0 - self.t0) * 1000
        self.spans.append(sp)
        self._stack.append(name)
        try:
            yield sp
        except BaseException as e:  # noqa: BLE001 - record, then let it propagate
            sp.status = "error"
            sp.error = f"{type(e).__name__}: {e}"[:300]
            raise
        finally:
            sp.duration_ms = (time.perf_counter() - sp.t0) * 1000
            self._stack.pop()

    def to_list(self) -> list[dict]:
        return [s.to_dict() for s in self.spans]
