"""Shared helpers: auth, simulated clock, errors, member resolution, prescription gate, distance."""
import math
import os
from datetime import date, datetime, timedelta, timezone

from fastapi import Header, HTTPException

DEFAULT_TODAY = os.environ.get("SIRU_TODAY", "2026-11-24")
# Open decision (clarification email Q1): does an approved prescription cover same-generic brands?
RX_COVERS_SAME_GENERIC = os.environ.get("RX_COVERS_SAME_GENERIC", "true").lower() == "true"
# F13: "user_chooses" (default) or "siru_picks"
PHARMACY_CHOICE_MODE = os.environ.get("PHARMACY_CHOICE_MODE", "user_chooses")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


async def require_key(x_internal_key: str | None = Header(default=None)):
    """N9: only internal callers holding the shared key may call the platform."""
    if not x_internal_key or x_internal_key != os.environ["MOCK_API_KEY"]:
        err(401, "unauthorized", "missing or wrong X-Internal-Key")


def today_dep(x_siru_today: str | None = Header(default=None)) -> date:
    try:
        return date.fromisoformat(x_siru_today or DEFAULT_TODAY)
    except ValueError:
        err(400, "bad_date", "X-Siru-Today must be YYYY-MM-DD")


def now_at(today: date) -> datetime:
    """Simulated 'now': the configured day with the real UTC time of day."""
    real = datetime.now(timezone.utc)
    return datetime.combine(today, real.time(), tzinfo=timezone.utc)


def plus_days(d: date, n: int) -> date:
    return d + timedelta(days=n)


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lng2) - float(lng1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


async def get_customer(conn, customer_id: str) -> dict:
    cur = await conn.execute("SELECT * FROM customers WHERE id = %s", (customer_id,))
    row = await cur.fetchone()
    if not row:
        err(404, "customer_not_found", f"unknown customer {customer_id}")
    return row


async def resolve_member(conn, customer_id: str, member_id: int | None) -> dict:
    """The household member an action is for; defaults to the customer's 'self' member (O8)."""
    if member_id is None:
        cur = await conn.execute(
            "SELECT * FROM household_members WHERE customer_id = %s AND relation = 'self'", (customer_id,))
    else:
        cur = await conn.execute(
            "SELECT * FROM household_members WHERE id = %s AND customer_id = %s", (member_id, customer_id))
    row = await cur.fetchone()
    if not row:
        err(404, "member_not_found", "household member not found for this customer")
    return row


async def valid_prescription(conn, member_id: int, product_id: int, today: date) -> dict | None:
    """The prescription gate: approved, unexpired, for this member, covering this product."""
    cur = await conn.execute(
        """
        SELECT pr.id, pr.product_id, pr.valid_until, rp.name AS prescribed_product,
               (pr.product_id = tp.id) AS exact
        FROM prescriptions pr
        JOIN products rp ON rp.id = pr.product_id
        JOIN products tp ON tp.id = %(pid)s
        WHERE pr.member_id = %(mid)s AND pr.status = 'approved' AND pr.valid_until >= %(today)s
          AND (pr.product_id = tp.id OR (%(generic)s AND rp.generic_name = tp.generic_name))
        ORDER BY exact DESC, pr.valid_until DESC
        LIMIT 1
        """,
        {"pid": product_id, "mid": member_id, "today": today, "generic": RX_COVERS_SAME_GENERIC},
    )
    row = await cur.fetchone()
    if not row:
        return None
    return {
        "prescription_id": row["id"],
        "valid_until": row["valid_until"].isoformat(),
        "covers": "exact" if row["exact"] else "same_generic",
        "prescribed_product": row["prescribed_product"],
    }


def member_view(m: dict) -> dict:
    return {"id": m["id"], "name": m["name"], "relation": m["relation"]}
