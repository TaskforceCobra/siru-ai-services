"""siru-ai-service HTTP API.

POST /v1/concierge/turn   one streaming turn (text/event-stream): text, tool_status, card, done, error
                          (+ transcript, router, agent, tool_call, tool_result, memory, guard, llm, checkpoint,
                          turn_end when trace is on)
N9: identity comes only from X-Customer-Id set by the gateway (the local UI here), with X-Concierge-Key.
"""
import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import memory, threads
from .config import DEFAULT_TODAY
from .db import close_pool, open_pool, pool
from .guardrails import load_policy
from .tools import REGISTRY, ToolContext, run_tool
from .turn import TurnRequest, TurnRunner

_background: set = set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await open_pool()
    for attempt in range(30):            # the database may still be migrating or resetting
        try:
            await load_policy(force=True)
            break
        except Exception:  # noqa: BLE001
            if attempt == 29:
                raise
            await asyncio.sleep(2)
    sweeper = asyncio.create_task(resume_orphans())
    yield
    sweeper.cancel()
    await close_pool()


app = FastAPI(title="siru-ai-service", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])


def identity(x_customer_id: str | None = Header(default=None), x_concierge_key: str | None = Header(default=None)) -> str:
    if not x_concierge_key or x_concierge_key != os.environ["CONCIERGE_API_KEY"]:
        raise HTTPException(401, "missing or wrong X-Concierge-Key")
    if not x_customer_id:
        raise HTTPException(401, "missing X-Customer-Id")
    return x_customer_id


def sim_today(x_siru_today: str | None = Header(default=None)) -> date:
    return date.fromisoformat(x_siru_today) if x_siru_today else DEFAULT_TODAY


class TurnIn(BaseModel):
    turn_id: str | None = None
    thread_id: str | None = None
    kind: str = "text"               # text | voice | tap | photo | open
    text: str | None = None
    tap: dict | None = None
    audio_b64: str | None = None
    audio_mime: str | None = None
    browser_transcript: str | None = None
    image_b64: str | None = None
    image_mime: str | None = None
    member_id: int | None = None
    language: str | None = None
    trace: bool = True


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n".encode()


@app.post("/v1/concierge/turn")
async def turn(body: TurnIn, customer_id: str = Depends(identity), today: date = Depends(sim_today)):
    if body.kind not in ("text", "voice", "tap", "photo", "open"):
        raise HTTPException(400, "bad kind")
    req = TurnRequest(customer_id=customer_id, turn_id=body.turn_id or f"tu_{uuid.uuid4().hex[:16]}", kind=body.kind,
                      today=today, thread_id=body.thread_id, text=body.text, tap=body.tap, audio_b64=body.audio_b64,
                      audio_mime=body.audio_mime, browser_transcript=body.browser_transcript, image_b64=body.image_b64, image_mime=body.image_mime,
                      member_id=body.member_id, language=body.language, trace=body.trace)
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: str, data: dict):
        await queue.put((event, data))

    async def runner():
        try:
            await TurnRunner(req, emit).run()
        finally:
            await queue.put(None)

    # The turn runs to completion even if the client disconnects; its state is checkpointed as it goes.
    task = asyncio.create_task(runner())
    _background.add(task)
    task.add_done_callback(_background.discard)

    async def stream():
        yield sse("turn", {"turn_id": req.turn_id})
        while True:
            item = await queue.get()
            if item is None:
                return
            yield sse(*item)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def resume_orphans():
    """Any instance picks up turns whose worker died mid-turn (stale heartbeat), with no client attached."""
    while True:
        await asyncio.sleep(5)
        try:
            async with pool().connection() as conn:
                cur = await conn.execute(
                    f"""SELECT t.id, t.customer_id, t.thread_id, t.kind, t.sim_date FROM turns t WHERE t.status = 'running'
                        AND t.heartbeat_at < now() - interval '{threads.STALE_SECONDS * 3} seconds' LIMIT 5""")
                rows = await cur.fetchall()
            for r in rows:
                async def drop(_e, _d):
                    return None
                await TurnRunner(TurnRequest(customer_id=r["customer_id"], turn_id=r["id"], kind=r["kind"],
                                             today=r["sim_date"], thread_id=r["thread_id"], trace=False), drop).run()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass


@app.get("/v1/concierge/thread")
async def current_thread(thread_id: str | None = None, customer_id: str = Depends(identity)):
    """F3: the server holds the conversation; the UI rebuilds the chat from here after any restart."""
    th = None
    if thread_id:
        async with pool().connection() as conn:
            th = await (await conn.execute("SELECT * FROM threads WHERE id = %s AND customer_id = %s",
                                           (thread_id, customer_id))).fetchone()
    th = th or await threads.latest_thread(customer_id)
    if not th:
        return {"thread": None, "items": []}
    items = []
    for m in await threads.messages(th["id"]):
        v = m.get("visible") or {}
        if m["role"] == "user" and (v.get("user_text") or v.get("tap") or v.get("photo")):
            items.append({"role": "user", "turn_id": m["turn_id"], "text": v.get("user_text") or v.get("tap") or "Prescription photo"})
        elif m["role"] == "user" and isinstance(m["content"], str) and not m["content"].startswith("[") :
            items.append({"role": "user", "turn_id": m["turn_id"], "text": m["content"]})
        if v.get("text") or v.get("cards"):
            items.append({"role": "assistant", "turn_id": m["turn_id"], "text": " ".join(v.get("text", [])),
                          "cards": v.get("cards", [])})
    async with pool().connection() as conn:
        running = await (await conn.execute(
            "SELECT id FROM turns WHERE thread_id = %s AND status = 'running' ORDER BY started_at DESC LIMIT 1",
            (th["id"],))).fetchone()
    return {"thread": {"id": th["id"], "language": th["language"], "window_start": th["window_start"],
                       "summary": th["summary"]}, "items": items, "running_turn": running and running["id"]}


@app.get("/v1/concierge/profile")
async def profile(customer_id: str = Depends(identity), today: date = Depends(sim_today)):
    from .tools._api import profile as fetch
    return await fetch(ToolContext(customer_id, today))


@app.delete("/v1/concierge/turns/{turn_id}")
async def delete_turn(turn_id: str, customer_id: str = Depends(identity)):
    """Delete one exchange (message, reply, cards, trace). Orders and memories are not affected."""
    res = await threads.delete_turn(turn_id, customer_id)
    if not res["deleted"]:
        raise HTTPException(409 if res["reason"] == "turn_running" else 404, res["reason"])
    return res


@app.delete("/v1/concierge/threads/{thread_id}")
async def delete_thread(thread_id: str, customer_id: str = Depends(identity)):
    res = await threads.delete_thread(thread_id, customer_id)
    if not res["deleted"]:
        raise HTTPException(409 if res["reason"] == "turn_running" else 404, res["reason"])
    return res


@app.get("/v1/concierge/turns/{turn_id}/trace")
async def turn_trace(turn_id: str, customer_id: str = Depends(identity)):
    t = await threads.get_turn(turn_id)
    if not t or t["customer_id"] != customer_id:
        raise HTTPException(404, "no such turn")
    return {"turn": t, "events": await threads.trace_for_turn(turn_id)}


@app.get("/v1/concierge/orders/{order_id}")
async def order_card(order_id: int, customer_id: str = Depends(identity), today: date = Depends(sim_today)):
    """Order status card, refreshed in place by the UI (e.g. after a pharmacist approves)."""
    res = await run_tool("track_order", ToolContext(customer_id, today), {"order_id": order_id})
    if res.card:
        # register the refreshed card (with its Pay buttons) in the thread that showed the order, so the
        # tap gate (C5) recognises its buttons
        async with pool().connection() as conn:
            row = await (await conn.execute("SELECT thread_id FROM cards WHERE card_id = %s", (res.card["card_id"],))).fetchone()
        if row:
            await threads.save_card(row["thread_id"], "refresh", res.card)
    return {"card": res.card, "order": res.data}


@app.get("/v1/concierge/memory")
async def memory_view(customer_id: str = Depends(identity), today: date = Depends(sim_today)):
    async with pool().connection() as conn:
        audit = await (await conn.execute(
            "SELECT id, memory_id, op, actor, reason, created_at FROM memory_audit WHERE customer_id = %s ORDER BY id DESC LIMIT 50",
            (customer_id,))).fetchall()
        mems = await (await conn.execute(
            "SELECT id, member_id, tier, text, source, created_at, updated_at, expires_at FROM memories WHERE customer_id = %s ORDER BY id",
            (customer_id,))).fetchall()
    return {"consents": await memory.consents(customer_id), "memories": mems, "audit": audit}


@app.get("/v1/concierge/metrics/latency")
async def latency(customer_id: str = Depends(identity)):
    return await threads.latency_report()


@app.get("/health")
async def health():
    async with pool().connection() as conn:
        await conn.execute("SELECT 1")
    p = await load_policy()
    return {"ok": True, "tools": len(REGISTRY), "guardrail_policy_version": p.version, "rules": len(p.rules)}
