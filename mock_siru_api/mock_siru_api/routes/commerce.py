"""Server-side cart, bill, order placement, payment and tracking.

Every price comes from `inventory`; every total is computed here; every write is idempotent.
"""
from datetime import date

from fastapi import APIRouter, Depends
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..common import err, get_customer, member_view, now_at, resolve_member, today_dep, valid_prescription
from ..db import pool

router = APIRouter()


async def _cart(conn, customer_id: str, member_id: int, lock: bool = False) -> dict | None:
    cur = await conn.execute(
        "SELECT * FROM orders WHERE customer_id = %s AND for_member_id = %s AND status = 'cart'"
        + (" FOR UPDATE" if lock else ""), (customer_id, member_id))
    return await cur.fetchone()


async def _price(conn, pharmacy_id: int, product_id: int) -> dict:
    cur = await conn.execute(
        """SELECT i.price_paise, i.stock_qty, p.name, p.prescription_required
           FROM inventory i JOIN products p ON p.id = i.product_id
           WHERE i.pharmacy_id = %s AND i.product_id = %s""", (pharmacy_id, product_id))
    row = await cur.fetchone()
    if not row:
        err(404, "not_stocked", "this pharmacy does not stock this product")
    return row


async def _delivery(conn, pharmacy_id: int) -> int:
    cur = await conn.execute("SELECT delivery_charge_paise FROM pharmacies WHERE id = %s", (pharmacy_id,))
    row = await cur.fetchone()
    if not row:
        err(404, "pharmacy_not_found", f"unknown pharmacy {pharmacy_id}")
    return row["delivery_charge_paise"]


async def _bill(conn, order: dict) -> dict:
    """Itemised bill straight from the database. Integer paise only."""
    lines, subtotal = [], 0
    for it in order["items"]:
        cur = await conn.execute("SELECT name, pack, prescription_required FROM products WHERE id = %s",
                                 (it["product_id"],))
        p = await cur.fetchone()
        line_total = it["price_paise"] * it["qty"]
        subtotal += line_total
        lines.append({"product_id": it["product_id"], "name": p["name"], "pack": p["pack"],
                      "prescription_required": p["prescription_required"], "qty": it["qty"],
                      "unit_price_paise": it["price_paise"], "line_total_paise": line_total})
    delivery = await _delivery(conn, order["pharmacy_id"]) if lines else 0
    cur = await conn.execute("SELECT name FROM pharmacies WHERE id = %s", (order["pharmacy_id"],))
    ph = await cur.fetchone()
    cur = await conn.execute("SELECT * FROM household_members WHERE id = %s", (order["for_member_id"],))
    member = await cur.fetchone()
    return {"order_id": order["id"], "status": order["status"], "pharmacy_id": order["pharmacy_id"],
            "pharmacy": ph["name"], "for_member": member_view(member) if member else None, "lines": lines,
            "subtotal_paise": subtotal, "delivery_paise": delivery, "total_paise": subtotal + delivery,
            "needs_pharmacist_review": any(l["prescription_required"] for l in lines),
            "payment_method": order.get("payment_method"), "idempotency_key": order.get("idempotency_key"),
            "created_at": order["created_at"]}


async def _recompute_total(conn, order_id: int, items: list, pharmacy_id: int, now):
    subtotal = sum(i["price_paise"] * i["qty"] for i in items)
    total = subtotal + (await _delivery(conn, pharmacy_id) if items else 0)
    await conn.execute("UPDATE orders SET items = %s, total_paise = %s, pharmacy_id = %s, updated_at = %s WHERE id = %s",
                       (Jsonb(items), total, pharmacy_id, now, order_id))


# ---------------------------------------------------------------- cart
@router.get("/v1/cart")
async def view_cart(customer_id: str, for_member_id: int | None = None):
    async with pool.connection() as conn:
        member = await resolve_member(conn, customer_id, for_member_id)
        cart = await _cart(conn, customer_id, member["id"])
        if not cart:
            return {"empty": True, "for_member": member_view(member), "lines": []}
        return {"empty": not cart["items"]} | await _bill(conn, cart)


class AddItem(BaseModel):
    customer_id: str
    for_member_id: int | None = None
    pharmacy_id: int
    product_id: int
    qty: int = Field(ge=0, le=20, description="0 removes the item")
    replace_cart: bool = False


@router.post("/v1/cart/items")
async def add_to_cart(body: AddItem, today: date = Depends(today_dep)):
    async with pool.connection() as conn, conn.transaction():
        await get_customer(conn, body.customer_id)
        member = await resolve_member(conn, body.customer_id, body.for_member_id)
        now = now_at(today)
        cart = await _cart(conn, body.customer_id, member["id"], lock=True)
        if body.qty > 0:
            price = await _price(conn, body.pharmacy_id, body.product_id)
            if price["prescription_required"] and not await valid_prescription(conn, member["id"], body.product_id, today):
                err(403, "prescription_required",
                    f"{price['name']} needs a valid prescription for {member['name']}")
            if price["stock_qty"] < body.qty:
                err(409, "out_of_stock", f"only {price['stock_qty']} in stock", stock_qty=price["stock_qty"])
        if cart is None:
            cur = await conn.execute(
                """INSERT INTO orders (customer_id, for_member_id, pharmacy_id, items, total_paise, status, created_at, updated_at)
                   VALUES (%s, %s, %s, '[]', 0, 'cart', %s, %s) RETURNING *""",
                (body.customer_id, member["id"], body.pharmacy_id, now, now))
            cart = await cur.fetchone()
        items = list(cart["items"])
        if items and cart["pharmacy_id"] != body.pharmacy_id:
            if not body.replace_cart:
                err(409, "cart_pharmacy_mismatch", "the cart holds items from another pharmacy",
                    cart_pharmacy_id=cart["pharmacy_id"])
            items = []
        items = [i for i in items if i["product_id"] != body.product_id]
        if body.qty > 0:
            items.append({"product_id": body.product_id, "qty": body.qty, "price_paise": price["price_paise"]})
        await _recompute_total(conn, cart["id"], items, body.pharmacy_id, now)
        cart = await _cart(conn, body.customer_id, member["id"])
        return await _bill(conn, cart)


@router.delete("/v1/cart")
async def clear_cart(customer_id: str, for_member_id: int | None = None):
    async with pool.connection() as conn, conn.transaction():
        member = await resolve_member(conn, customer_id, for_member_id)
        await conn.execute("DELETE FROM orders WHERE customer_id = %s AND for_member_id = %s AND status = 'cart'",
                           (customer_id, member["id"]))
    return {"cleared": True, "for_member": member_view(member)}


@router.get("/v1/cart/bill")
async def present_bill(customer_id: str, for_member_id: int | None = None, today: date = Depends(today_dep)):
    """Re-prices every line from inventory now, so the bill shown is the bill charged."""
    async with pool.connection() as conn, conn.transaction():
        member = await resolve_member(conn, customer_id, for_member_id)
        cart = await _cart(conn, customer_id, member["id"], lock=True)
        if not cart or not cart["items"]:
            err(409, "cart_empty", "nothing in the cart")
        items = []
        for it in cart["items"]:
            price = await _price(conn, cart["pharmacy_id"], it["product_id"])
            items.append({**it, "price_paise": price["price_paise"]})
        await _recompute_total(conn, cart["id"], items, cart["pharmacy_id"], now_at(today))
        return await _bill(conn, await _cart(conn, customer_id, member["id"]))


# ---------------------------------------------------------------- orders
class PlaceOrder(BaseModel):
    customer_id: str
    for_member_id: int | None = None
    idempotency_key: str = Field(min_length=8)
    expected_total_paise: int | None = None


@router.post("/v1/orders")
async def place_order(body: PlaceOrder, today: date = Depends(today_dep)):
    """O4: a repeated key returns the same order. O5/M8: the Rx gate is re-checked here, always."""
    async with pool.connection() as conn:
        existing = await _by_key(conn, body.idempotency_key)
        if existing:
            if existing["customer_id"] != body.customer_id:
                err(409, "idempotency_conflict", "key already used")
            return {"replayed": True} | await _bill(conn, existing)
        try:
            async with conn.transaction():
                member = await resolve_member(conn, body.customer_id, body.for_member_id)
                cart = await _cart(conn, body.customer_id, member["id"], lock=True)
                if not cart or not cart["items"]:
                    err(409, "cart_empty", "nothing in the cart to order")
                if body.expected_total_paise is not None and body.expected_total_paise != cart["total_paise"]:
                    err(409, "bill_changed", "the bill changed since it was shown; show it again",
                        total_paise=cart["total_paise"])
                needs_review = False
                for it in cart["items"]:
                    price = await _price(conn, cart["pharmacy_id"], it["product_id"])
                    if price["prescription_required"]:
                        needs_review = True
                        if not await valid_prescription(conn, member["id"], it["product_id"], today):
                            err(403, "prescription_required", f"{price['name']} needs a valid prescription")
                    cur = await conn.execute(
                        """UPDATE inventory SET stock_qty = stock_qty - %s
                           WHERE pharmacy_id = %s AND product_id = %s AND stock_qty >= %s""",
                        (it["qty"], cart["pharmacy_id"], it["product_id"], it["qty"]))
                    if cur.rowcount != 1:
                        err(409, "out_of_stock", f"{price['name']} is no longer in stock")
                status = "awaiting_pharmacist" if needs_review else "placed"
                now = now_at(today)
                await conn.execute(
                    "UPDATE orders SET status = %s, idempotency_key = %s, created_at = %s, updated_at = %s WHERE id = %s",
                    (status, body.idempotency_key, now, now, cart["id"]))
                if needs_review:
                    await conn.execute(
                        """INSERT INTO pharmacist_requests (customer_id, member_id, kind, ref_id, summary, created_at)
                           VALUES (%s, %s, 'order_review', %s, %s, %s)""",
                        (body.customer_id, member["id"], cart["id"],
                         f"Order #{cart['id']} for {member['name']} has prescription items to check", now))
        except pg_errors.UniqueViolation:
            # a concurrent retry with the same key won the race; return its order
            existing = await _by_key(conn, body.idempotency_key)
            return {"replayed": True} | await _bill(conn, existing)
        order = await _order(conn, cart["id"])
        return {"replayed": False} | await _bill(conn, order)


async def _by_key(conn, key: str) -> dict | None:
    cur = await conn.execute("SELECT * FROM orders WHERE idempotency_key = %s", (key,))
    return await cur.fetchone()


async def _order(conn, order_id: int) -> dict:
    cur = await conn.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
    row = await cur.fetchone()
    if not row:
        err(404, "order_not_found", f"unknown order {order_id}")
    return row


class StartPayment(BaseModel):
    customer_id: str
    method: str = Field(pattern="^(upi|cod)$")
    idempotency_key: str = Field(min_length=8)


@router.post("/v1/orders/{order_id}/payments")
async def start_payment(order_id: int, body: StartPayment, today: date = Depends(today_dep)):
    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT * FROM payments WHERE idempotency_key = %s", (body.idempotency_key,))
        prior = await cur.fetchone()
        order = await _order(conn, order_id)
        if order["customer_id"] != body.customer_id:
            err(404, "order_not_found", f"unknown order {order_id}")
        if prior:
            return {"replayed": True, "payment": prior} | await _bill(conn, order)
        if order["status"] == "awaiting_pharmacist":
            err(409, "awaiting_pharmacist", "a pharmacist must approve this order before payment")
        if order["status"] != "placed" or order["payment_method"] is not None:
            err(409, "not_payable", f"order is {order['status']}" +
                (f" with {order['payment_method']}" if order["payment_method"] else ""))
        now = now_at(today)
        if body.method == "upi":
            status, new_status, ref = "succeeded", "paid", f"MOCKUPI{order_id:06d}"
        else:
            status, new_status, ref = "pending_on_delivery", "placed", None
        cur = await conn.execute(
            """INSERT INTO payments (order_id, method, amount_paise, status, upi_ref, idempotency_key, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (order_id, body.method, order["total_paise"], status, ref, body.idempotency_key, now))
        payment = await cur.fetchone()
        await conn.execute("UPDATE orders SET status = %s, payment_method = %s, updated_at = %s WHERE id = %s",
                           (new_status, body.method, now, order_id))
        return {"replayed": False, "payment": payment} | await _bill(conn, await _order(conn, order_id))


@router.get("/v1/orders/{order_id}")
async def track_order(order_id: int, customer_id: str):
    async with pool.connection() as conn:
        order = await _order(conn, order_id)
        if order["customer_id"] != customer_id:
            err(404, "order_not_found", f"unknown order {order_id}")
        cur = await conn.execute("SELECT method, status, amount_paise, upi_ref FROM payments WHERE order_id = %s",
                                 (order_id,))
        payments = await cur.fetchall()
        cur = await conn.execute(
            "SELECT id, status FROM pharmacist_requests WHERE kind = 'order_review' AND ref_id = %s", (order_id,))
        review = await cur.fetchone()
        bill = await _bill(conn, order)
    steps = ["awaiting_pharmacist", "placed", "paid", "delivered"] if bill["needs_pharmacist_review"] \
        else ["placed", "paid", "delivered"]
    return bill | {"payments": payments, "pharmacist_review": review, "timeline": steps,
                   "updated_at": order["updated_at"]}


@router.post("/v1/admin/orders/{order_id}/advance")
async def advance_delivery(order_id: int, today: date = Depends(today_dep)):
    """Demo helper: mark a placed/paid order delivered."""
    async with pool.connection() as conn, conn.transaction():
        order = await _order(conn, order_id)
        if order["status"] not in ("placed", "paid") or order["payment_method"] is None:
            err(409, "not_deliverable", f"order is {order['status']}")
        await conn.execute("UPDATE orders SET status = 'delivered', updated_at = %s WHERE id = %s",
                           (now_at(today), order_id))
        if order["payment_method"] == "cod":
            await conn.execute("UPDATE payments SET status = 'succeeded' WHERE order_id = %s", (order_id,))
    return {"order_id": order_id, "status": "delivered"}
