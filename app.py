"""Night Watch: real-time rule engine API (GET /health, POST /decide).

Runs on a single asyncio event loop, so all state changes are serialised without locks.
Each night (session_id) has its own state; events are re-ordered by seq, with a gap
timeout after which a missing seq is given up (a late copy then gets 409 STALE_SEQ).
"""
import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from engine import Session
from validate import ApiError, validate_accounts, validate_shape

app = FastAPI(title="Night Watch")
SESSIONS = {}


def canon(ev):
    e = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(e, sort_keys=True, ensure_ascii=False)


class Night:
    def __init__(self):
        self.session = None  # engine.Session once SESSION_START is processed
        self.next_seq = 1
        self.done = {}  # seq -> (canon, status, body)
        self.pending = {}  # seq -> (canon, event, future)
        self.timer = None
        self.gap_ms = 1500

    def process_one(self, ev):
        if ev["type"] == "SESSION_START" and self.session is None:
            self.session = Session(ev)
            self.gap_ms = self.session.gap_ms
        status, body = self.session.process(ev)
        return status, body

    def drain(self):
        start = self.next_seq
        while self.next_seq in self.pending:
            c, ev, fut = self.pending.pop(self.next_seq)
            try:
                status, body = self.process_one(ev)
            except Exception as exc:  # never let one event kill the night
                status, body = 200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [],
                                     "actions": [], "explanation": f"internal error: {exc}"}
            self.done[ev["seq"]] = (c, status, body)
            self.next_seq += 1
            if not fut.done():
                fut.set_result((status, body))
        if self.next_seq != start and self.timer is not None:
            self.timer.cancel()
            self.timer = None
        self.arm_timer()

    def arm_timer(self):
        if self.pending and self.timer is None:
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(self.gap_ms / 1000.0, self.give_up)
        elif not self.pending and self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def give_up(self):
        self.timer = None
        if not self.pending:
            return
        # skip every missing seq up to the lowest pending one
        self.next_seq = min(self.pending)
        self.drain()


def err(status, code):
    return JSONResponse(status_code=status, content={"error": code})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except Exception:
        return err(400, "MALFORMED_JSON")
    try:
        validate_shape(ev)
    except ApiError as e:
        return err(e.status, e.code)

    sid, seq = ev["session_id"], ev["seq"]
    night = SESSIONS.get(sid)
    if ev["type"] == "SESSION_START" and night is None:
        if seq != 1:
            return err(400, "INVALID_FIELD")
        night = SESSIONS[sid] = Night()
    if night is None or (night.session is None and ev["type"] != "SESSION_START"):
        return err(400, "UNKNOWN_SESSION")
    if night.session is not None:
        try:
            validate_accounts(ev, night.session.accounts)
        except ApiError as e:
            return err(e.status, e.code)

    c = canon(ev)
    if seq in night.done:
        c0, status, body = night.done[seq]
        if c0 != c:
            return err(409, "PAYLOAD_MISMATCH")
        return JSONResponse(status_code=status, content=body)
    if seq in night.pending:
        c0, _, fut = night.pending[seq]
        if c0 != c:
            return err(409, "PAYLOAD_MISMATCH")
        status, body = await asyncio.shield(fut)
        return JSONResponse(status_code=status, content=body)
    if seq < night.next_seq:
        return err(409, "STALE_SEQ")

    fut = asyncio.get_running_loop().create_future()
    night.pending[seq] = (c, ev, fut)
    night.drain()
    try:
        status, body = await asyncio.wait_for(asyncio.shield(fut), timeout=7.0)
    except asyncio.TimeoutError:
        return err(409, "STALE_SEQ")
    return JSONResponse(status_code=status, content=body)
