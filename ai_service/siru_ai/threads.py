"""Server-held threads (F3), turn checkpoints (N7) and traces (N12). Any worker can serve any turn (N1):
all state is in Postgres, nothing lives in process memory between steps."""
import json
import time
import uuid
from datetime import date

from psycopg.types.json import Jsonb

from .db import pool

WINDOW_MESSAGES = 30      # messages sent to the model before older turns are summarised (N5)
KEEP_TURNS = 6
STALE_SECONDS = int(__import__('os').environ.get('TURN_STALE_SECONDS', '6'))  # a running turn without a heartbeat for this long is treated as crashed


async def get_or_create_thread(thread_id: str | None, customer_id: str, language: str) -> dict:
    async with pool().connection() as conn, conn.transaction():
        if thread_id:
            cur = await conn.execute("SELECT * FROM threads WHERE id = %s", (thread_id,))
            row = await cur.fetchone()
            if row:
                if row["customer_id"] != customer_id:
                    raise PermissionError("thread belongs to another customer")
                return row
        tid = thread_id or f"th_{uuid.uuid4().hex[:16]}"
        cur = await conn.execute(
            "INSERT INTO threads (id, customer_id, language) VALUES (%s, %s, %s) RETURNING *",
            (tid, customer_id, language))
        return await cur.fetchone()


async def latest_thread(customer_id: str) -> dict | None:
    async with pool().connection() as conn:
        cur = await conn.execute("SELECT * FROM threads WHERE customer_id = %s ORDER BY updated_at DESC LIMIT 1",
                                 (customer_id,))
        return await cur.fetchone()


async def get_turn(turn_id: str) -> dict | None:
    async with pool().connection() as conn:
        cur = await conn.execute("SELECT * FROM turns WHERE id = %s", (turn_id,))
        return await cur.fetchone()


async def start_turn(turn_id: str, thread_id: str, customer_id: str, kind: str, redacted_input: dict,
                     sim_date: date) -> dict:
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute(
            """INSERT INTO turns (id, thread_id, customer_id, kind, input, sim_date)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
            (turn_id, thread_id, customer_id, kind, Jsonb(redacted_input), sim_date))
        return await cur.fetchone()


async def claim_stale_turn(turn_id: str) -> bool:
    """Take over a crashed turn: only if it is still running and its heartbeat is stale."""
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute(
            f"""UPDATE turns SET heartbeat_at = now() WHERE id = %s AND status = 'running'
                AND heartbeat_at < now() - interval '{STALE_SECONDS} seconds' RETURNING id""", (turn_id,))
        return (await cur.fetchone()) is not None


async def heartbeat(turn_id: str, step: int | None = None):
    async with pool().connection() as conn:
        if step is None:
            await conn.execute("UPDATE turns SET heartbeat_at = now() WHERE id = %s", (turn_id,))
        else:
            await conn.execute("UPDATE turns SET heartbeat_at = now(), step = %s WHERE id = %s", (step, turn_id))


async def append_message(thread_id: str, turn_id: str, role: str, content, visible: dict | None = None) -> int:
    """Append-only. Checkpoint = the transcript itself: a resumed turn continues from its last message."""
    async with pool().connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (thread_id,))
        cur = await conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 AS n FROM thread_messages WHERE thread_id = %s",
                                 (thread_id,))
        seq = (await cur.fetchone())["n"]
        await conn.execute(
            "INSERT INTO thread_messages (thread_id, seq, turn_id, role, content, visible) VALUES (%s,%s,%s,%s,%s,%s)",
            (thread_id, seq, turn_id, role, Jsonb(content), Jsonb(visible) if visible else None))
        await conn.execute("UPDATE threads SET updated_at = now() WHERE id = %s", (thread_id,))
        return seq


async def messages(thread_id: str, from_seq: int = 0) -> list[dict]:
    async with pool().connection() as conn:
        cur = await conn.execute(
            "SELECT seq, turn_id, role, content, visible FROM thread_messages WHERE thread_id = %s AND seq >= %s ORDER BY seq",
            (thread_id, from_seq))
        return await cur.fetchall()


async def save_card(thread_id: str, turn_id: str, card: dict):
    async with pool().connection() as conn:
        await conn.execute(
            """INSERT INTO cards (card_id, thread_id, turn_id, type, data) VALUES (%s,%s,%s,%s,%s)
               ON CONFLICT (card_id) DO UPDATE SET data = EXCLUDED.data, turn_id = EXCLUDED.turn_id""",
            (card["card_id"], thread_id, turn_id, card["type"], Jsonb(card)))


async def find_card_for_tap(thread_id: str, tap_card_id: str) -> dict | None:
    """C5: a tap is honoured only if it names a card (or a button on a card) this thread was shown."""
    async with pool().connection() as conn:
        cur = await conn.execute(
            """SELECT * FROM cards WHERE thread_id = %s AND (card_id = %s OR data->'buttons' @> %s
                 OR EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(data->'doctors','[]'::jsonb)) d
                            WHERE d->'buttons' @> %s))
               ORDER BY created_at DESC LIMIT 1""",
            (thread_id, tap_card_id, Jsonb([{"card_id": tap_card_id}]), Jsonb([{"card_id": tap_card_id}])))
        return await cur.fetchone()


async def mark_card(card_id: str, status: str):
    async with pool().connection() as conn:
        await conn.execute("UPDATE cards SET status = %s WHERE card_id = %s", (status, card_id))


class Trace:
    """Collects trace events for one turn; persists them and hands them to the SSE stream."""

    def __init__(self, turn_id: str, seq_start: int = 0):
        self.turn_id = turn_id
        self.seq = seq_start
        self.t0 = time.perf_counter()

    def ms(self) -> int:
        return int((time.perf_counter() - self.t0) * 1000)

    async def add(self, type_: str, data: dict) -> dict:
        ev = {"type": type_, "at_ms": self.ms(), **data}
        async with pool().connection() as conn:
            await conn.execute(
                "INSERT INTO trace_events (turn_id, seq, type, data, at_ms) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (self.turn_id, self.seq, type_, Jsonb(json.loads(json.dumps(data, default=str))), ev["at_ms"]))
        self.seq += 1
        return ev


async def next_trace_seq(turn_id: str) -> int:
    async with pool().connection() as conn:
        cur = await conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 AS n FROM trace_events WHERE turn_id = %s", (turn_id,))
        return (await cur.fetchone())["n"]


async def finish_turn(turn_id: str, *, status: str, route: str | None, usage: dict, first_text_ms: int | None,
                      total_ms: int):
    async with pool().connection() as conn:
        await conn.execute(
            """UPDATE turns SET status = %s, route = COALESCE(%s, route), finished_at = now(), heartbeat_at = now(),
                 first_text_ms = COALESCE(first_text_ms, %s), total_ms = %s,
                 input_tokens = input_tokens + %s, output_tokens = output_tokens + %s,
                 cache_read_tokens = cache_read_tokens + %s, cache_write_tokens = cache_write_tokens + %s,
                 cost_inr = cost_inr + %s, model_calls = model_calls + %s
               WHERE id = %s""",
            (status, route, first_text_ms, total_ms, usage.get("input_tokens", 0), usage.get("output_tokens", 0),
             usage.get("cache_read_tokens", 0), usage.get("cache_write_tokens", 0), usage.get("cost_inr", 0),
             usage.get("model_calls", 0), turn_id))


async def trace_for_turn(turn_id: str) -> list[dict]:
    async with pool().connection() as conn:
        cur = await conn.execute("SELECT seq, type, data, at_ms FROM trace_events WHERE turn_id = %s ORDER BY seq", (turn_id,))
        return await cur.fetchall()


async def latency_report() -> dict:
    """N4: first-text latency p50/p95 for normal turns and photo turns."""
    async with pool().connection() as conn:
        cur = await conn.execute(
            """SELECT CASE WHEN kind = 'photo' THEN 'photo' ELSE 'normal' END AS k, count(*) AS n,
                      percentile_cont(0.5) WITHIN GROUP (ORDER BY first_text_ms) AS p50,
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY first_text_ms) AS p95,
                      avg(cost_inr) AS avg_cost_inr
               FROM turns WHERE status = 'done' AND first_text_ms IS NOT NULL AND kind <> 'tap'
               GROUP BY 1""")
        return {r["k"]: {"turns": r["n"], "first_text_ms_p50": round(r["p50"] or 0),
                         "first_text_ms_p95": round(r["p95"] or 0), "avg_cost_inr": float(r["avg_cost_inr"] or 0)}
                for r in await cur.fetchall()}


async def set_window(thread_id: str, window_start: int, summary: str):
    async with pool().connection() as conn:
        await conn.execute("UPDATE threads SET window_start = %s, summary = %s WHERE id = %s",
                           (window_start, summary, thread_id))


async def delete_turn(turn_id: str, customer_id: str) -> dict:
    """Customer deletes one exchange: its messages, cards and trace events are hard-deleted.
    Platform records (orders, payments, bookings, prescriptions) are untouched; memories are managed separately.
    Removing a whole turn keeps user/assistant alternation intact for the next model call."""
    async with pool().connection() as conn, conn.transaction():
        t = await (await conn.execute("SELECT * FROM turns WHERE id = %s FOR UPDATE", (turn_id,))).fetchone()
        if not t or t["customer_id"] != customer_id:
            return {"deleted": False, "reason": "not_found"}
        if t["status"] == "running":
            return {"deleted": False, "reason": "turn_running"}
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (t["thread_id"],))
        m = await conn.execute("DELETE FROM thread_messages WHERE turn_id = %s", (turn_id,))
        c = await conn.execute("DELETE FROM cards WHERE turn_id = %s", (turn_id,))
        e = await conn.execute("DELETE FROM trace_events WHERE turn_id = %s", (turn_id,))
        await conn.execute("UPDATE turns SET input = '{\"deleted\": true}'::jsonb WHERE id = %s", (turn_id,))
        return {"deleted": True, "turn_id": turn_id, "messages": m.rowcount, "cards": c.rowcount, "trace_events": e.rowcount}


async def delete_thread(thread_id: str, customer_id: str) -> dict:
    async with pool().connection() as conn, conn.transaction():
        th = await (await conn.execute("SELECT * FROM threads WHERE id = %s FOR UPDATE", (thread_id,))).fetchone()
        if not th or th["customer_id"] != customer_id:
            return {"deleted": False, "reason": "not_found"}
        running = await (await conn.execute(
            "SELECT 1 FROM turns WHERE thread_id = %s AND status = 'running' AND heartbeat_at > now() - interval '30 seconds'",
            (thread_id,))).fetchone()
        if running:
            return {"deleted": False, "reason": "turn_running"}
        await conn.execute("DELETE FROM trace_events WHERE turn_id IN (SELECT id FROM turns WHERE thread_id = %s)", (thread_id,))
        await conn.execute("DELETE FROM cards WHERE thread_id = %s", (thread_id,))
        m = await conn.execute("DELETE FROM thread_messages WHERE thread_id = %s", (thread_id,))
        await conn.execute("DELETE FROM turns WHERE thread_id = %s", (thread_id,))
        await conn.execute("DELETE FROM threads WHERE id = %s", (thread_id,))
        return {"deleted": True, "thread_id": thread_id, "messages": m.rowcount}


async def add_visible_card(thread_id: str, turn_id: str, card: dict):
    """Attach a card shown after the reply was saved to that turn's last message, so a reload shows it too.
    Only the UI-facing `visible` column changes; the model's transcript is untouched (append-only)."""
    async with pool().connection() as conn:
        await conn.execute(
            """UPDATE thread_messages SET visible = jsonb_set(COALESCE(visible, '{}'::jsonb), '{cards}',
                   COALESCE(visible->'cards', '[]'::jsonb) || %s::jsonb)
               WHERE id = (SELECT max(id) FROM thread_messages WHERE thread_id = %s AND turn_id = %s)""",
            (Jsonb([card]), thread_id, turn_id))
