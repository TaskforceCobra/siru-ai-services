"""Booking tools: suggest a doctor, book on tap."""
from . import ToolContext, ToolResult, tool
from ._api import api
from .commerce import new_card_id


@tool("list_doctors", "booking", "core",
      "Doctors with free slots today (general or diabetology). Suggesting a doctor is fine; booking needs a tap.",
      {"properties": {"speciality": {"type": "string", "enum": ["general", "diabetology"]},
                      "member_id": {"type": "integer"}}},
      tables=["doctors", "doctor_slots", "appointments"])
async def list_doctors(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/doctors", params={"speciality": args.get("speciality")})
    card_id = new_card_id()
    card = {"type": "doctors", "card_id": card_id, "date": res.data.get("date"), "doctors": [
        {"doctor_id": d["id"], "name": d["name"], "speciality": d["speciality"], "fee_paise": d["fee_paise"],
         "buttons": [{"label": s["starts_at"], "action": "book_appointment", "card_id": f"{card_id}-{s['slot_id']}",
                      "payload": {"slot_id": s["slot_id"], "for_member_id": args.get("member_id")}}
                     for s in d["free_slots"]]}
        for d in res.data.get("doctors", [])]} if res.ok else None
    return ToolResult(res.data, card=card, endpoint="GET /v1/doctors")


@tool("book_appointment", "booking", "core", "TAP ONLY. Book the tapped doctor slot.",
      {"properties": {"slot_id": {"type": "integer"}, "member_id": {"type": "integer"}}, "required": ["slot_id"]},
      tables=["appointments", "doctor_slots"], requires_tap=True)
async def book_appointment(ctx: ToolContext, args: dict) -> ToolResult:
    key = f"book-{ctx.tap.card_id}"
    res = await api(ctx, "POST", "/v1/appointments", write=True, idempotent=True,
                    json={"customer_id": ctx.customer_id, "for_member_id": args.get("member_id"),
                          "slot_id": args["slot_id"], "idempotency_key": key})
    appt = res.data.get("appointment") if res.ok else None
    card = {"type": "appointment", "status": "booked", **appt} if appt else None
    return ToolResult(res.data | {"idempotency_key": key}, card=card, endpoint="POST /v1/appointments")
