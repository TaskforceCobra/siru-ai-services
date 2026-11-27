"""Consented, sourced, audited long-term memory (F7, M1-M10).

Records (prescriptions, orders, usual pharmacy) are NOT stored here; they are read live from the
platform. This store holds only what the customer told SIRU, under the matching consent.
"""
from datetime import date, datetime, time, timedelta, timezone

from psycopg.types.json import Jsonb

from .db import pool

TIER_SCOPE = {"health": "health", "household": "household", "preference": "preference", "profile": None}
# M7 retention by tier (days after last update); None = until withdrawn
TIER_TTL_DAYS = {"health": 365, "preference": 180, "household": None, "profile": None}
# C10: a remembered allergy to a class also flags its members
ALLERGY_CLASSES = {"penicillin": ["amoxicillin", "ampicillin", "penicillin"],
                   "sulfa": ["sulfamethoxazole", "sulfasalazine"]}


def sim_now(today: date) -> datetime:
    return datetime.combine(today, datetime.now(timezone.utc).time(), tzinfo=timezone.utc)


def source_label(today: date, channel: str = "chat") -> str:
    return f"told SIRU in {channel}, {today.day} {today:%b}"


async def audit(conn, customer_id: str, memory_id: int | None, op: str, actor: str, reason: str, today: date):
    await conn.execute(
        "INSERT INTO memory_audit (customer_id, memory_id, op, actor, reason, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
        (customer_id, memory_id, op, actor, reason, sim_now(today)))


async def consent(conn, customer_id: str, scope: str) -> dict | None:
    """Latest decision for a scope; None if never asked."""
    cur = await conn.execute(
        "SELECT * FROM memory_consents WHERE customer_id = %s AND scope = %s ORDER BY decided_at DESC, id DESC LIMIT 1",
        (customer_id, scope))
    return await cur.fetchone()


async def consents(customer_id: str) -> dict:
    async with pool().connection() as conn:
        out = {}
        for scope in ("health", "household", "preference"):
            c = await consent(conn, customer_id, scope)
            out[scope] = c["state"] if c else "not_asked"
        return out


async def set_consent(customer_id: str, scope: str, state: str, channel: str, today: date,
                      wording_version: str = "consent-v1") -> dict:
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute(
            """INSERT INTO memory_consents (customer_id, scope, state, channel, wording_version, decided_at)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
            (customer_id, scope, state, channel, wording_version, sim_now(today)))
        row = await cur.fetchone()
        if state == "withdrawn":
            # withdrawing a scope forgets everything written under it
            cur = await conn.execute(
                "DELETE FROM memories WHERE customer_id = %s AND tier = %s RETURNING id", (customer_id, scope))
            for r in await cur.fetchall():
                await audit(conn, customer_id, r["id"], "forget", "user", f"{scope} consent withdrawn", today)
        return row


async def write(customer_id: str, tier: str, text: str, today: date, *, member_id: int | None = None,
                relation: dict | None = None, source: str | None = None, actor: str = "agent",
                reason: str = "customer told SIRU") -> dict:
    """Write a memory if (and only if) the matching consent is granted. C9: no health memory without consent."""
    if tier not in TIER_SCOPE:
        return {"written": False, "reason": f"unknown tier {tier}"}
    scope = TIER_SCOPE[tier]
    async with pool().connection() as conn, conn.transaction():
        c = await consent(conn, customer_id, scope) if scope else None
        if scope and (c is None or c["state"] != "granted"):
            state = c["state"] if c else "not_asked"
            await audit(conn, customer_id, None, "denied", actor, f"{tier} memory not written: {scope} consent {state}", today)
            return {"written": False, "reason": f"{scope}_consent_{state}"}
        now = sim_now(today)
        ttl = TIER_TTL_DAYS[tier]
        expires = now + timedelta(days=ttl) if ttl else None
        cur = await conn.execute(
            """SELECT id FROM memories WHERE customer_id = %s AND member_id IS NOT DISTINCT FROM %s
               AND tier = %s AND lower(text) = lower(%s)""", (customer_id, member_id, tier, text))
        dup = await cur.fetchone()
        if dup:
            await conn.execute("UPDATE memories SET updated_at = %s, expires_at = %s WHERE id = %s", (now, expires, dup["id"]))
            await audit(conn, customer_id, dup["id"], "update", actor, "re-confirmed by customer", today)
            return {"written": True, "memory_id": dup["id"], "deduplicated": True}
        cur = await conn.execute(
            """INSERT INTO memories (customer_id, member_id, tier, text, relation, source, consent_id,
                                     created_at, updated_at, expires_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (customer_id, member_id, tier, text, Jsonb(relation) if relation else None,
             source or source_label(today), c["id"] if c else None, now, now, expires))
        mid = (await cur.fetchone())["id"]
        await audit(conn, customer_id, mid, "write", actor, reason, today)
        return {"written": True, "memory_id": mid, "expires_at": expires.isoformat() if expires else "until withdrawn"}


async def list_all(customer_id: str, today: date, actor: str = "user", reason: str = "customer asked what SIRU remembers") -> list[dict]:
    """M6: everything kept, each view audited."""
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute(
            """SELECT id, member_id, tier, text, relation, source, created_at, updated_at, expires_at
               FROM memories WHERE customer_id = %s AND (expires_at IS NULL OR expires_at > %s)
               ORDER BY tier, id""", (customer_id, sim_now(today)))
        rows = await cur.fetchall()
        for r in rows:
            await audit(conn, customer_id, r["id"], "view", actor, reason, today)
        return rows


async def recall(customer_id: str, today: date) -> list[dict]:
    """Read path for a turn: unexpired memories, health first (safety relevant), then household,
    preference, profile; capped so the prompt stays bounded. Each recall is audited as a view."""
    order = {"health": 0, "household": 1, "preference": 2, "profile": 3}
    rows = await list_all(customer_id, today, actor="agent", reason="recalled into turn context")
    rows.sort(key=lambda r: (order[r["tier"]], -r["updated_at"].timestamp()))
    return rows[:12]


async def correct(customer_id: str, memory_id: int, text: str, today: date, relation: dict | None = None,
                  actor: str = "user") -> dict:
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT * FROM memories WHERE id = %s AND customer_id = %s FOR UPDATE",
                                 (memory_id, customer_id))
        row = await cur.fetchone()
        if not row:
            return {"updated": False, "reason": "not_found"}
        now = sim_now(today)
        ttl = TIER_TTL_DAYS[row["tier"]]
        await conn.execute(
            """UPDATE memories SET text = %s, relation = COALESCE(%s, relation), source = %s, updated_at = %s,
               expires_at = %s WHERE id = %s""",
            (text, Jsonb(relation) if relation else None, f"corrected by you in chat, {today.day} {today:%b}",
             now, now + timedelta(days=ttl) if ttl else None, memory_id))
        await audit(conn, customer_id, memory_id, "update", actor, "corrected by customer", today)
        return {"updated": True, "memory_id": memory_id}


async def forget(customer_id: str, today: date, *, memory_id: int | None = None, tier: str | None = None,
                 everything: bool = False, actor: str = "user") -> dict:
    """Hard delete (DPDP erasure). The audit row keeps the id and reason, never the text."""
    if not (memory_id or tier or everything):
        return {"forgotten": 0, "reason": "nothing selected"}
    async with pool().connection() as conn, conn.transaction():
        cur = await conn.execute(
            """DELETE FROM memories WHERE customer_id = %(c)s
               AND (%(all)s OR id = %(id)s OR tier = %(tier)s) RETURNING id, tier""",
            {"c": customer_id, "all": everything, "id": memory_id, "tier": tier})
        gone = await cur.fetchall()
        what = "everything" if everything else (f"all {tier} memories" if tier else f"memory {memory_id}")
        for r in gone:
            await audit(conn, customer_id, r["id"], "forget", actor, f"customer asked to forget {what}", today)
        return {"forgotten": len(gone), "ids": [r["id"] for r in gone]}


async def allergy_conflicts(customer_id: str, member_ids: list[int | None], products: list[dict]) -> list[dict]:
    """C10: remembered allergies (relation allergic_to) that match a product's name or generic."""
    async with pool().connection() as conn:
        cur = await conn.execute(
            """SELECT id, member_id, text, relation, source FROM memories
               WHERE customer_id = %s AND relation ? 'allergic_to'""", (customer_id,))
        rows = await cur.fetchall()
    hits = []
    for m in rows:
        if m["member_id"] not in member_ids:
            continue
        allergen = str(m["relation"]["allergic_to"]).lower()
        terms = ALLERGY_CLASSES.get(allergen, [allergen])
        for p in products:
            hay = f"{p.get('name', '')} {p.get('generic_name', '')}".lower()
            if any(t in hay for t in terms):
                hits.append({"memory_id": m["id"], "member_id": m["member_id"], "allergen": allergen,
                             "product_id": p.get("product_id"), "product": p.get("name"),
                             "memory_text": m["text"], "source": m["source"]})
    return hits
