"""The wire contract between backend and UI. One Event shape for SSE and (later) WS."""
import json
from typing import Any, Literal

from pydantic import BaseModel

EventType = Literal[
    "step", "sources", "token", "grounding", "retract", "tool_start", "tool_result", "tool_error",
    "trace", "escalated", "fallback", "error", "done",
]


class Event(BaseModel):
    seq: int
    type: EventType
    data: dict[str, Any]


def sse_format(ev: Event) -> str:
    return f"id: {ev.seq}\nevent: {ev.type}\ndata: {json.dumps(ev.data, default=str)}\n\n"


SSE_HEARTBEAT = ": keep-alive\n\n"
