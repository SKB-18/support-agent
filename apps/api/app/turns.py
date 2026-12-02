"""TurnManager: one active turn per session (latest wins), an in-memory event log that SSE
consumers tail (so a dropped client can resume with ?after=seq), persistence, and cancellation.

ponytail: the event log is in-process memory (single-instance deploy). Move it to Redis/DB for multi-instance.
"""
import asyncio
import logging
import time
import uuid

from app.agent import Deps, TurnContext, build_trace, run_turn
from app.events import Event
from app.session import Store

log = logging.getLogger("turns")
KEEP_FINISHED_S = 600


class Turn:
    def __init__(self, session_id: str, turn_id: str | None = None):
        self.id = turn_id or str(uuid.uuid4())
        self.session_id = session_id
        self.events: list[Event] = []
        self.done = False
        self.status = "running"
        self.consumers = 0
        self.task: asyncio.Task | None = None
        self.finished_at: float | None = None
        self._ev = asyncio.Event()  # swapped on every change; single-threaded loop => no locks needed

    def _notify(self):
        ev, self._ev = self._ev, asyncio.Event()
        ev.set()

    async def emit(self, type_: str, data: dict):
        self.events.append(Event(seq=len(self.events), type=type_, data=data))
        self._notify()

    async def finish(self):
        self.done, self.finished_at = True, time.time()
        self._notify()

    async def tail(self, after: int = 0, heartbeat: float = 15.0):
        """Yields Events, or None as a heartbeat tick while idle."""
        i = max(0, after)
        while True:
            while i < len(self.events):
                yield self.events[i]
                i += 1
            if self.done:
                return
            ev = self._ev  # captured with no await since the checks above, so no missed wake-up
            try:
                await asyncio.wait_for(ev.wait(), heartbeat)
            except TimeoutError:
                yield None


class TurnManager:
    def __init__(self, deps: Deps, store: Store):
        self.deps, self.store = deps, store
        self.turns: dict[str, Turn] = {}
        self.active: dict[str, Turn] = {}

    def get(self, turn_id: str) -> Turn | None:
        return self.turns.get(turn_id)

    def _gc(self):
        cutoff = time.time() - KEEP_FINISHED_S
        for tid in [t.id for t in self.turns.values() if t.finished_at and t.finished_at < cutoff]:
            self.turns.pop(tid, None)

    async def cancel(self, turn: Turn, wait: float = 3.0):
        if turn.task and not turn.done:
            turn.task.cancel()
            await asyncio.wait({turn.task}, timeout=wait)

    async def start(self, session_id: str, text: str, chaos: dict, modality: str = "chat") -> Turn:
        self._gc()
        old = self.active.get(session_id)
        if old and not old.done:
            await self.cancel(old)  # latest wins
        turn = Turn(session_id)
        self.turns[turn.id] = turn
        self.active[session_id] = turn
        turn.task = asyncio.create_task(self._run(turn, text, chaos, modality))
        return turn

    def detach_later(self, turn: Turn):
        """Called when the last consumer disconnects: keep running for the resume window, then cancel."""
        async def _later():
            await asyncio.sleep(self.deps.settings.stream_grace_s)
            if not turn.done and turn.consumers == 0:
                await self.cancel(turn)
        asyncio.get_running_loop().create_task(_later())

    async def _run(self, turn: Turn, text: str, chaos: dict, modality: str):
        t0 = time.perf_counter()
        state = await self.store.get_state(turn.session_id) or {}
        history = await self.store.messages(turn.session_id, limit=self.deps.settings.history_window)
        await self.store.add_message(turn.session_id, "user", text, turn.id, modality)
        tc = TurnContext(session_id=turn.session_id, state=state, history=history, user_text=text,
                         modality=modality, chaos=chaos)
        status = "done"
        try:
            await run_turn(self.deps, tc, turn.emit)
        except asyncio.CancelledError:
            status = "cancelled"
        except Exception as e:  # noqa: BLE001
            status = "error"
            tc.result.outcome = "error"
            log.exception("turn failed")
            await turn.emit("error", {"code": "internal", "message": "Something went wrong on our side",
                                      "recoverable": True, "detail": type(e).__name__})
        finally:
            await self._finalize(turn, tc, status, (time.perf_counter() - t0) * 1000)

    async def _finalize(self, turn: Turn, tc: TurnContext, status: str, total_ms: float):
        res = tc.result
        try:
            if res.text.strip():
                await self.store.add_message(turn.session_id, "assistant", res.text, turn.id, tc.modality,
                                             interrupted=status == "cancelled")
            await self.store.save_state(turn.session_id, tc.state)
            trace = build_trace(tc, total_ms, self.deps.settings.gate_tau)
            await turn.emit("trace", trace)
            await self.store.save_turn({"id": turn.id, "session_id": turn.session_id, "status": status,
                                        "outcome": res.outcome, "model": res.model, "ttft_ms": int(res.ttft_ms or 0),
                                        "total_ms": int(total_ms), "tokens_in": res.tokens_in, "tokens_out": res.tokens_out,
                                        "cost": res.cost, "trace": trace})
        except Exception:  # noqa: BLE001 - persistence trouble must not hang the stream
            log.exception("finalize failed")
            await turn.emit("error", {"code": "not_saved", "message": "This reply could not be saved", "recoverable": True})
        turn.status = status
        await turn.emit("done", {"turn_id": turn.id, "status": status, "outcome": res.outcome})
        await turn.finish()
