"""Task event stream: persist first (SQLite = durable log with seq), then broadcast live.

Envelope: {event, task_id, ts, seq, ...payload}. Live-only events (message_delta) carry no seq.
Replay: SSE `id: <seq>` + Last-Event-ID / ?last_seq. Bounded subscriber queues; slow consumers are
dropped (they can reconnect and replay from the DB).
"""
import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

from app import db

TERMINAL = {"task_completed", "task_failed", "task_cancelled"}
QUEUE_SIZE = 256


class EventHub:
    def __init__(self) -> None:
        self.subs: dict[str, set[asyncio.Queue]] = {}

    def subscribe(self, task_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.subs.setdefault(task_id, set()).add(q)
        return q

    def unsubscribe(self, task_id: str, q: asyncio.Queue) -> None:
        self.subs.get(task_id, set()).discard(q)

    def publish(self, task_id: str, event: dict) -> None:
        for q in list(self.subs.get(task_id, ())):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # slow consumer: detach and wake it with a sentinel
                self.unsubscribe(task_id, q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait({"event": "_overflow"})


HUB = EventHub()


def persist_event(task_id: str, event: str, payload: dict) -> dict:
    ts = datetime.now(UTC).isoformat()
    with db.write() as conn:
        seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM task_events WHERE task_id=?",
                           (task_id,)).fetchone()[0]
        conn.execute("INSERT INTO task_events (task_id, seq, event, payload, ts) VALUES (?,?,?,?,?)",
                     (task_id, seq, event, json.dumps(payload, ensure_ascii=False, default=str), ts))
    return {"event": event, "task_id": task_id, "ts": ts, "seq": seq, **payload}


def replay(task_id: str, after_seq: int = 0) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM task_events WHERE task_id=? AND seq>? ORDER BY seq",
                            (task_id, after_seq)).fetchall()
    return [{"event": r["event"], "task_id": task_id, "ts": r["ts"], "seq": r["seq"],
             **json.loads(r["payload"])} for r in rows]


class TaskStream:
    """The `emit(event, payload)` callable handed to orchestrator/agents for one root task."""

    FLUSH_CHARS, FLUSH_SECS = 120, 0.15

    def __init__(self, task_id: str, hub: EventHub = HUB):
        self.task_id, self.hub = task_id, hub
        self.buf: dict[str, str] = {}
        self.last_flush = time.monotonic()

    def _flush(self) -> None:
        for agent, text in self.buf.items():
            if text:
                self.hub.publish(self.task_id, {"event": "message_delta", "task_id": self.task_id,
                                                "agent": agent, "text": text})
        self.buf.clear()
        self.last_flush = time.monotonic()

    def __call__(self, event: str, payload: dict[str, Any]) -> None:
        if event == "message_delta":  # live-only, batched
            agent = payload.get("agent", "agent")
            self.buf[agent] = self.buf.get(agent, "") + payload.get("text", "")
            if (sum(map(len, self.buf.values())) >= self.FLUSH_CHARS
                    or time.monotonic() - self.last_flush >= self.FLUSH_SECS):
                self._flush()
            return
        self._flush()
        self.hub.publish(self.task_id, persist_event(self.task_id, event, payload))

    def close(self) -> None:
        self._flush()
