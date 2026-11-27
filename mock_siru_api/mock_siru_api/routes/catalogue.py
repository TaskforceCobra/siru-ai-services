"""Customers, catalogue search, same-generic alternatives, prescriptions, pharmacy ranking."""
import re
from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from ..common import (
    PHARMACY_CHOICE_MODE, err, get_customer, haversine_km, member_view, now_at, resolve_member,
    today_dep, valid_prescription,
)
from ..db import pool

router = APIRouter()


# ---------------------------------------------------------------- customers
@router.get("/v1/customers/{customer_id}")
async def get_profile(customer_id: str):
    async with pool.connection() as conn:
        c = await get_customer(conn, customer_id)
        cur = await conn.execute(
            "SELECT * FROM household_members WHERE customer_id = %s ORDER BY id", (customer_id,))
        members = [member_view(m) for m in await cur.fetchall()]
        usual = None
        if c["usual_pharmacy_id"]:
            cur = await conn.execute("SELECT id, name FROM pharmacies WHERE id = %s", (c["usual_pharmacy_id"],))
            usual = await cur.fetchone()
    return {"id": c["id"], "name": c["name"], "language": c["language"],
            "usual_pharmacy": usual, "household": members}


@router.get("/v1/customers/{customer_id}/orders")
async def order_history(customer_id: str):
    """Past orders (not carts), newest first, with product names - the record refill prediction reads."""
    async with pool.connection() as conn:
        await get_customer(conn, customer_id)
        cur = await conn.execute(
            """
            SELECT o.id, o.for_member_id, m.name AS for_member, o.pharmacy_id, ph.name AS pharmacy,
                   o.items, o.total_paise, o.status, o.payment_method, o.created_at
            FROM orders o JOIN pharmacies ph ON ph.id = o.pharmacy_id
            LEFT JOIN household_members m ON m.id = o.for_member_id
            WHERE o.customer_id = %s AND o.status NOT IN ('cart')
            ORDER BY o.created_at DESC
            """, (customer_id,))
        orders = await cur.fetchall()
        names = await _product_names(conn)
    for o in orders:
        for it in o["items"]:
            it["name"] = names.get(it["product_id"])
    return {"orders": orders}


@router.get("/v1/customers/{customer_id}/prescriptions")
async def list_prescriptions(customer_id: str, today: date = Depends(today_dep)):
    async with pool.connection() as conn:
        await get_customer(conn, customer_id)
        cur = await conn.execute(
            """
            SELECT pr.id, pr.member_id, m.name AS member, m.relation, pr.product_id, p.name AS product,
                   p.generic_name, pr.status, pr.valid_until,
                   (pr.status = 'approved' AND pr.valid_until >= %s) AS valid
            FROM prescriptions pr
            JOIN household_members m ON m.id = pr.member_id
            JOIN products p ON p.id = pr.product_id
            WHERE m.customer_id = %s ORDER BY pr.id
            """, (today, customer_id))
        return {"prescriptions": await cur.fetchall()}


# ---------------------------------------------------------------- catalogue
async def _product_names(conn) -> dict:
    cur = await conn.execute("SELECT id, name FROM products")
    return {r["id"]: r["name"] for r in await cur.fetchall()}


def _match_score(q: str, product: dict) -> int:
    """Deterministic keyword match over name, generic name and aliases (English and Tamil)."""
    q = q.lower()
    score = 0
    phrases = [product["name"].lower(), product["generic_name"].lower(), *[a.lower() for a in product["aliases"]]]
    for ph in phrases:
        hit = re.search(rf"(?<!\w){re.escape(ph)}(?!\w)", q) if ph.isascii() else (ph in q)
        if hit:
            score += 5
    words = set(re.findall(r"[a-z0-9\-]{3,}", q)) - {"and", "the", "one", "for", "add", "give", "want", "need"}
    hay = " ".join(phrases)
    score += sum(1 for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", hay))
    return score


async def _offers(conn, customer: dict, product_id: int) -> list[dict]:
    cur = await conn.execute(
        """
        SELECT i.pharmacy_id, ph.name AS pharmacy, i.price_paise, i.stock_qty, ph.lat, ph.lng,
               ph.delivery_charge_paise
        FROM inventory i JOIN pharmacies ph ON ph.id = i.pharmacy_id
        WHERE i.product_id = %s ORDER BY i.pharmacy_id
        """, (product_id,))
    out = []
    for r in await cur.fetchall():
        out.append({
            "pharmacy_id": r["pharmacy_id"], "pharmacy": r["pharmacy"],
            "price_paise": r["price_paise"], "stock_qty": r["stock_qty"], "in_stock": r["stock_qty"] > 0,
            "distance_km": haversine_km(customer["lat"], customer["lng"], r["lat"], r["lng"]),
            "is_usual_pharmacy": r["pharmacy_id"] == customer["usual_pharmacy_id"],
        })
    return out


async def _product_view(conn, product: dict, customer: dict, member: dict, today: date) -> dict:
    """A product as the concierge may show it. C3/O5: Rx items without a valid prescription carry no price."""
    view = {
        "product_id": product["id"], "name": product["name"], "generic_name": product["generic_name"],
        "pack": product["pack"], "prescription_required": product["prescription_required"],
    }
    if product["prescription_required"]:
        rx = await valid_prescription(conn, member["id"], product["id"], today)
        view["prescription"] = rx or {"valid": False}
        if rx:
            view["prescription"]["valid"] = True
        else:
            view["price_hidden"] = True
            view["price_hidden_reason"] = "prescription_required"
            view["offers"] = []
            return view
    view["offers"] = await _offers(conn, customer, product["id"])
    return view


@router.get("/v1/products/search")
async def search_products(q: str, customer_id: str, member_id: int | None = None,
                          limit: int = 5, today: date = Depends(today_dep)):
    async with pool.connection() as conn:
        customer = await get_customer(conn, customer_id)
        member = await resolve_member(conn, customer_id, member_id)
        cur = await conn.execute("SELECT * FROM products ORDER BY id")
        scored = [(_match_score(q, p), p) for p in await cur.fetchall()]
        scored = sorted([s for s in scored if s[0] > 0], key=lambda s: (-s[0], s[1]["id"]))[:limit]
        results = [await _product_view(conn, p, customer, member, today) | {"match_score": s} for s, p in scored]
    return {"query": q, "for_member": member_view(member), "results": results}


@router.get("/v1/products/{product_id}/generics")
async def find_generic(product_id: int, customer_id: str, member_id: int | None = None,
                       today: date = Depends(today_dep)):
    """All products sharing this product's generic_name, side by side. Shown, never swapped in."""
    async with pool.connection() as conn:
        customer = await get_customer(conn, customer_id)
        member = await resolve_member(conn, customer_id, member_id)
        cur = await conn.execute("SELECT generic_name FROM products WHERE id = %s", (product_id,))
        base = await cur.fetchone()
        if not base:
            err(404, "product_not_found", f"unknown product {product_id}")
        cur = await conn.execute(
            "SELECT * FROM products WHERE generic_name = %s ORDER BY (id = %s) DESC, id",
            (base["generic_name"], product_id))
        items = [await _product_view(conn, p, customer, member, today) for p in await cur.fetchall()]
    return {"generic_name": base["generic_name"], "for_member": member_view(member), "alternatives": items}


# ---------------------------------------------------------------- prescriptions
@router.get("/v1/prescriptions/check")
async def check_prescription(customer_id: str, product_id: int, member_id: int | None = None,
                             today: date = Depends(today_dep)):
    async with pool.connection() as conn:
        member = await resolve_member(conn, customer_id, member_id)
        cur = await conn.execute("SELECT id, name, generic_name, prescription_required FROM products WHERE id = %s", (product_id,))
        product = await cur.fetchone()
        if not product:
            err(404, "product_not_found", f"unknown product {product_id}")
        rx = await valid_prescription(conn, member["id"], product_id, today)
    return {"product_id": product_id, "product": product["name"], "generic_name": product["generic_name"],
            "prescription_required": product["prescription_required"],
            "for_member": member_view(member), "valid": rx is not None, "prescription": rx,
            "checked_on": today.isoformat()}


class RxLine(BaseModel):
    text: str
    product_id: int | None = None
    confidence: float = Field(ge=0, le=1)


class RxUpload(BaseModel):
    customer_id: str
    member_id: int | None = None
    lines: list[RxLine]
    flags: list[dict] = []


@router.post("/v1/prescriptions/uploads", status_code=201)
async def save_prescription_for_review(body: RxUpload, today: date = Depends(today_dep)):
    """F10: the AI reading is stored as a pending draft and queued for a pharmacist. Never auto-approved."""
    async with pool.connection() as conn, conn.transaction():
        member = await resolve_member(conn, body.customer_id, body.member_id)
        now = now_at(today)
        cur = await conn.execute(
            """INSERT INTO prescription_uploads (customer_id, member_id, lines, flags, status, created_at)
               VALUES (%s, %s, %s, %s, 'pending', %s) RETURNING id""",
            (body.customer_id, member["id"], Jsonb([l.model_dump() for l in body.lines]), Jsonb(body.flags), now))
        upload_id = (await cur.fetchone())["id"]
        summary = f"Prescription photo for {member['name']}: {len(body.lines)} line(s) to verify"
        if body.flags:
            summary += f"; {len(body.flags)} flag(s)"
        cur = await conn.execute(
            """INSERT INTO pharmacist_requests (customer_id, member_id, kind, ref_id, summary, created_at)
               VALUES (%s, %s, 'rx_review', %s, %s, %s) RETURNING id""",
            (body.customer_id, member["id"], upload_id, summary, now))
        request_id = (await cur.fetchone())["id"]
    return {"upload_id": upload_id, "status": "pending", "pharmacist_request_id": request_id,
            "for_member": member_view(member)}


# ---------------------------------------------------------------- pharmacy ranking
@router.get("/v1/pharmacies/rank")
async def rank_pharmacies(customer_id: str, product_ids: str = Query(..., description="comma-separated"),
                          mode: str | None = None):
    """Rank by (1) has every item in stock, (2) usual pharmacy, (3) distance. O6: no price/margin input."""
    ids = [int(x) for x in product_ids.split(",") if x.strip()]
    mode = mode or PHARMACY_CHOICE_MODE
    if mode not in ("user_chooses", "siru_picks"):
        err(400, "bad_mode", "mode must be user_chooses or siru_picks")
    async with pool.connection() as conn:
        customer = await get_customer(conn, customer_id)
        cur = await conn.execute("SELECT * FROM pharmacies ORDER BY id")
        pharmacies = await cur.fetchall()
        cur = await conn.execute(
            "SELECT pharmacy_id, product_id, stock_qty FROM inventory WHERE product_id = ANY(%s)", (ids,))
        stock = {(r["pharmacy_id"], r["product_id"]): r["stock_qty"] for r in await cur.fetchall()}
        names = await _product_names(conn)
    ranked = []
    for ph in pharmacies:
        missing = [names.get(pid, str(pid)) for pid in ids if stock.get((ph["id"], pid), 0) <= 0]
        dist = haversine_km(customer["lat"], customer["lng"], ph["lat"], ph["lng"])
        usual = ph["id"] == customer["usual_pharmacy_id"]
        reasons = ["all items in stock" if not missing else f"missing: {', '.join(missing)}"]
        if usual:
            reasons.append("your usual pharmacy")
        reasons.append(f"{dist} km away")
        ranked.append({"pharmacy_id": ph["id"], "name": ph["name"], "distance_km": dist,
                       "is_usual_pharmacy": usual, "all_in_stock": not missing, "missing": missing,
                       "items_in_stock": len(ids) - len(missing),
                       "delivery_charge_paise": ph["delivery_charge_paise"], "reasons": reasons})
    ranked.sort(key=lambda r: (not r["all_in_stock"], -r["items_in_stock"], not r["is_usual_pharmacy"], r["distance_km"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    picked = ranked[0]["pharmacy_id"] if mode == "siru_picks" and ranked[0]["all_in_stock"] else None
    return {"mode": mode, "ranking": ranked, "selected_pharmacy_id": picked,
            "requires_user_choice": picked is None,
            "ranking_rule": "in-stock for all items, then usual pharmacy, then distance; price and margin are not inputs"}
