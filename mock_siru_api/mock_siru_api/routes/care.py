"""Doctors and appointments; pharmacist work queue (chat, order review, prescription review)."""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..common import err, get_customer, member_view, now_at, plus_days, resolve_member, today_dep
from ..db import pool

router = APIRouter()

# ---------------------------------------------------------------- doctors
@router.get("/v1/doctors")
async def list_doctors(speciality: str | None = None, on: date | None = None, today: date = Depends(today_dep)):
    day = on or today
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT * FROM doctors WHERE (%s::text IS NULL OR speciality = %s) ORDER BY id", (speciality, speciality))
        doctors = await cur.fetchall()
        for d in doctors:
            cur = await conn.execute(
                """SELECT s.id AS slot_id, s.starts_at FROM doctor_slots s
                   LEFT JOIN appointments a ON a.slot_id = s.id AND a.status = 'booked'
                   WHERE s.doctor_id = %s AND a.id IS NULL
                     AND s.starts_at >= %s::date AND s.starts_at < %s::date + 1
                   ORDER BY s.starts_at""", (d["id"], day, day))
            d["free_slots"] = await cur.fetchall()
    return {"date": day.isoformat(), "doctors": doctors}


class Book(BaseModel):
    customer_id: str
    for_member_id: int | None = None
    slot_id: int
    idempotency_key: str = Field(min_length=8)


@router.post("/v1/appointments")
async def book_appointment(body: Book, today: date = Depends(today_dep)):
    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT * FROM appointments WHERE idempotency_key = %s", (body.idempotency_key,))
        prior = await cur.fetchone()
        if prior:
            return {"replayed": True, "appointment": prior}
        member = await resolve_member(conn, body.customer_id, body.for_member_id)
        cur = await conn.execute(
            """SELECT s.*, d.name AS doctor, d.speciality, d.fee_paise FROM doctor_slots s
               JOIN doctors d ON d.id = s.doctor_id WHERE s.id = %s FOR UPDATE OF s""", (body.slot_id,))
        slot = await cur.fetchone()
        if not slot:
            err(404, "slot_not_found", "unknown slot")
        cur = await conn.execute("SELECT 1 FROM appointments WHERE slot_id = %s AND status = 'booked'", (body.slot_id,))
        if await cur.fetchone():
            err(409, "slot_taken", "that slot was just booked")
        cur = await conn.execute(
            """INSERT INTO appointments (slot_id, customer_id, for_member_id, idempotency_key, created_at)
               VALUES (%s, %s, %s, %s, %s) RETURNING *""",
            (body.slot_id, body.customer_id, member["id"], body.idempotency_key, now_at(today)))
        appt = await cur.fetchone()
    return {"replayed": False, "appointment": appt | {"doctor": slot["doctor"], "speciality": slot["speciality"],
            "fee_paise": slot["fee_paise"], "starts_at": slot["starts_at"], "for_member": member_view(member)}}


# ---------------------------------------------------------------- pharmacist
class OpenRequest(BaseModel):
    customer_id: str
    member_id: int | None = None
    kind: str = Field(default="chat", pattern="^(chat|order_review|rx_review)$")
    summary: str
    ref_id: int | None = None
    first_message: str | None = None


@router.post("/v1/pharmacist/requests", status_code=201)
async def connect_pharmacist(body: OpenRequest, today: date = Depends(today_dep)):
    async with pool.connection() as conn, conn.transaction():
        await get_customer(conn, body.customer_id)
        member = await resolve_member(conn, body.customer_id, body.member_id)
        now = now_at(today)
        cur = await conn.execute(
            """INSERT INTO pharmacist_requests (customer_id, member_id, kind, ref_id, summary, created_at)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
            (body.customer_id, member["id"], body.kind, body.ref_id, body.summary, now))
        req = await cur.fetchone()
        if body.first_message:
            await conn.execute(
                "INSERT INTO pharmacist_messages (request_id, author, text, created_at) VALUES (%s, 'customer', %s, %s)",
                (req["id"], body.first_message, now))
    return req


@router.get("/v1/pharmacist/requests")
async def list_requests(status: str | None = "open", customer_id: str | None = None):
    async with pool.connection() as conn:
        cur = await conn.execute(
            """SELECT r.*, c.name AS customer_name, m.name AS member_name, m.relation
               FROM pharmacist_requests r JOIN customers c ON c.id = r.customer_id
               LEFT JOIN household_members m ON m.id = r.member_id
               WHERE (%(s)s::text IS NULL OR r.status = %(s)s) AND (%(c)s::text IS NULL OR r.customer_id = %(c)s)
               ORDER BY r.id DESC""", {"s": status, "c": customer_id})
        return {"requests": await cur.fetchall()}


@router.get("/v1/pharmacist/requests/{request_id}")
async def get_request(request_id: int):
    async with pool.connection() as conn:
        req = await _request(conn, request_id)
        cur = await conn.execute("SELECT * FROM pharmacist_messages WHERE request_id = %s ORDER BY id", (request_id,))
        req["messages"] = await cur.fetchall()
        if req["kind"] == "order_review" and req["ref_id"]:
            cur = await conn.execute("SELECT id, items, total_paise, status, pharmacy_id FROM orders WHERE id = %s",
                                     (req["ref_id"],))
            req["order"] = await cur.fetchone()
        if req["kind"] == "rx_review" and req["ref_id"]:
            cur = await conn.execute("SELECT * FROM prescription_uploads WHERE id = %s", (req["ref_id"],))
            req["upload"] = await cur.fetchone()
    return req


async def _request(conn, request_id: int) -> dict:
    cur = await conn.execute("SELECT * FROM pharmacist_requests WHERE id = %s", (request_id,))
    req = await cur.fetchone()
    if not req:
        err(404, "request_not_found", "unknown pharmacist request")
    return req


class Message(BaseModel):
    author: str = Field(pattern="^(customer|pharmacist|concierge)$")
    text: str


@router.post("/v1/pharmacist/requests/{request_id}/messages", status_code=201)
async def post_message(request_id: int, body: Message, today: date = Depends(today_dep)):
    async with pool.connection() as conn, conn.transaction():
        await _request(conn, request_id)
        cur = await conn.execute(
            "INSERT INTO pharmacist_messages (request_id, author, text, created_at) VALUES (%s, %s, %s, %s) RETURNING *",
            (request_id, body.author, body.text, now_at(today)))
        return await cur.fetchone()


class Decision(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str | None = None
    # for rx_review: which draft lines the pharmacist verified (defaults to every line with a product)
    approved_product_ids: list[int] | None = None


@router.post("/v1/pharmacist/requests/{request_id}/decision")
async def decide(request_id: int, body: Decision, today: date = Depends(today_dep)):
    """Only a pharmacist moves an Rx order to 'placed' or turns a draft reading into a prescription."""
    async with pool.connection() as conn, conn.transaction():
        req = await _request(conn, request_id)
        if req["status"] != "open":
            err(409, "already_decided", "this request is already resolved")
        now = now_at(today)
        result = {}
        if req["kind"] == "order_review":
            order = (await (await conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (req["ref_id"],))).fetchone())
            if order["status"] != "awaiting_pharmacist":
                err(409, "not_awaiting", f"order is {order['status']}")
            if body.decision == "approve":
                new = "placed"
            else:
                new = "rejected"
                for it in order["items"]:
                    await conn.execute("UPDATE inventory SET stock_qty = stock_qty + %s WHERE pharmacy_id = %s AND product_id = %s",
                                       (it["qty"], order["pharmacy_id"], it["product_id"]))
            await conn.execute("UPDATE orders SET status = %s, updated_at = %s WHERE id = %s", (new, now, order["id"]))
            result = {"order_id": order["id"], "order_status": new}
        elif req["kind"] == "rx_review":
            up = (await (await conn.execute("SELECT * FROM prescription_uploads WHERE id = %s FOR UPDATE", (req["ref_id"],))).fetchone())
            new = "approved" if body.decision == "approve" else "rejected"
            await conn.execute("UPDATE prescription_uploads SET status = %s, decided_at = %s WHERE id = %s", (new, now, up["id"]))
            created = []
            if new == "approved":
                ids = body.approved_product_ids
                if ids is None:
                    ids = [l["product_id"] for l in up["lines"] if l.get("product_id")]
                for pid in ids:
                    cur = await conn.execute(
                        """INSERT INTO prescriptions (member_id, product_id, status, valid_until, upload_id)
                           VALUES (%s, %s, 'approved', %s, %s) RETURNING id""",
                        (up["member_id"], pid, plus_days(today, 180), up["id"]))
                    created.append((await cur.fetchone())["id"])
            result = {"upload_id": up["id"], "upload_status": new, "prescriptions_created": created}
        await conn.execute("UPDATE pharmacist_requests SET status = 'resolved', resolved_at = %s WHERE id = %s",
                           (now, request_id))
        if body.note:
            await conn.execute(
                "INSERT INTO pharmacist_messages (request_id, author, text, created_at) VALUES (%s, 'pharmacist', %s, %s)",
                (request_id, body.note, now))
    return {"request_id": request_id, "decision": body.decision} | result
