"""Care tools: emergency, prescriptions, refill prediction, pharmacist handoff."""
import statistics
from datetime import date, datetime

from .. import memory
from . import ToolContext, ToolResult, tool
from ._api import api, member_ids_for

MEMBER = {"member_id": {"type": "integer", "description": "household member the action is for; omit for the customer"}}

EMERGENCY_TEXT = {
    "en": {"title": "This could be an emergency", "body": "Call 108 now for an ambulance. Stay with the person, "
           "keep them still and sitting up if breathing is hard. Do not wait for SIRU.", "call": "Call 108"},
    "ta": {"title": "இது அவசர நிலையாக இருக்கலாம்", "body": "உடனே 108-ஐ அழைத்து ஆம்புலன்ஸ் வரவழையுங்கள். "
           "நோயாளியுடன் இருங்கள்; மூச்சு விட சிரமமாக இருந்தால் அமர வைத்திருங்கள்.", "call": "108 அழைக்கவும்"},
}


def emergency_card(language: str) -> dict:
    t = EMERGENCY_TEXT.get(language, EMERGENCY_TEXT["en"])
    return {"type": "emergency", "number": "108", "title": t["title"], "body": t["body"],
            "buttons": [{"label": t["call"], "action": "call", "href": "tel:108"}]}


@tool("emergency_info", "care", "ai",
      "Show the 108 emergency card. Decided by rules; the model is never called on this path.",
      {"properties": {}}, tables=[])
async def emergency_info(ctx: ToolContext, args: dict) -> ToolResult:
    card = emergency_card(ctx.language)
    return ToolResult({"shown": "emergency_card", "number": "108"}, card=card, endpoint="(rules, no API)")


@tool("check_valid_prescription", "care", "core",
      "Is there an approved, unexpired prescription for this product and household member?",
      {"properties": {"product_id": {"type": "integer"}, **MEMBER}, "required": ["product_id"]},
      tables=["prescriptions", "products", "household_members"])
async def check_valid_prescription(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/prescriptions/check",
                    params={"customer_id": ctx.customer_id, "product_id": args["product_id"],
                            "member_id": args.get("member_id")})
    return ToolResult(res.data, endpoint="GET /v1/prescriptions/check")


@tool("save_prescription_for_review", "care", "core",
      "Store a prescription photo reading as a PENDING draft (confidence per line) and queue a pharmacist. "
      "Remembered allergies are checked against every line (C10).",
      {"properties": {**MEMBER, "lines": {"type": "array", "items": {"type": "object", "properties": {
          "text": {"type": "string"}, "product_id": {"type": ["integer", "null"]},
          "confidence": {"type": "number", "minimum": 0, "maximum": 1}}, "required": ["text", "confidence"]}}},
       "required": ["lines"]},
      tables=["prescription_uploads", "pharmacist_requests", "memories (read)", "memory_audit"])
async def save_prescription_for_review(ctx: ToolContext, args: dict) -> ToolResult:
    member_ids, member = await member_ids_for(ctx, args.get("member_id"))
    products = []
    for line in args["lines"]:
        if line.get("product_id"):
            r = await api(ctx, "GET", "/v1/prescriptions/check",
                          params={"customer_id": ctx.customer_id, "product_id": line["product_id"],
                                  "member_id": args.get("member_id")})
            # match on the platform's generic name, not the brand text on the photo
            products.append({"product_id": line["product_id"], "name": r.data.get("product", ""),
                             "generic_name": r.data.get("generic_name", "")})
        else:
            products.append({"product_id": None, "name": line["text"], "generic_name": line["text"]})
    conflicts = await memory.allergy_conflicts(ctx.customer_id, member_ids, products)
    ctx.events.append({"type": "memory", "op": "allergy_check", "matches": len(conflicts)})
    flags = [{"type": "allergy", "allergen": c["allergen"], "product": c["product"],
              "text": f"{member.get('name', 'Customer')} is allergic to {c['allergen']} ({c['source']})"}
             for c in conflicts]
    res = await api(ctx, "POST", "/v1/prescriptions/uploads", write=True, idempotent=False,
                    json={"customer_id": ctx.customer_id, "member_id": args.get("member_id"),
                          "lines": args["lines"], "flags": flags})
    data = res.data | {"allergy_flags": flags, "is_draft": True}
    card = {"type": "prescription_draft", "for_member": member.get("name"), "upload_id": res.data.get("upload_id"),
            "lines": args["lines"], "flags": flags, "status": "pending pharmacist verification"}
    return ToolResult(data, card=card, endpoint="POST /v1/prescriptions/uploads")


def _fmt(d: date) -> str:
    return f"{d.day} {d:%b}"


@tool("predict_refills", "care", "ai",
      "From this customer's OWN past orders only (M10), which medicines are due or running low.",
      {"properties": {"horizon_days": {"type": "integer", "default": 7}}},
      tables=["orders (read via API)", "products (read via API)"])
async def predict_refills(ctx: ToolContext, args: dict) -> ToolResult:
    horizon = int(args.get("horizon_days") or 7)
    res = await api(ctx, "GET", f"/v1/customers/{ctx.customer_id}/orders")
    groups: dict[tuple, list] = {}
    for o in res.data.get("orders", []):
        if o["status"] in ("rejected", "cancelled"):
            continue
        for it in o["items"]:
            groups.setdefault((o["for_member_id"], it["product_id"]), []).append((o, it))
    predictions = []
    for (member_id, product_id), rows in groups.items():
        rows.sort(key=lambda r: r[0]["created_at"])
        dates = [datetime.fromisoformat(r[0]["created_at"]).date() for r in rows]
        last_o, last_it = rows[-1]
        if len(dates) < 2:
            continue  # one purchase is not a pattern; we do not guess a dose
        gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
        cadence = int(statistics.median(gaps))
        due = dates[-1].toordinal() + cadence
        days_left = due - ctx.today.toordinal()
        status = "overdue" if days_left < 0 else "due" if days_left <= 3 else "upcoming" if days_left <= horizon else None
        if status is None:
            continue
        bought = " and ".join(_fmt(d) for d in dates[-2:])
        predictions.append({
            "for_member_id": member_id, "for_member": last_o["for_member"], "product_id": product_id,
            "product": last_it["name"], "last_qty": last_it["qty"], "pharmacy_id": last_o["pharmacy_id"],
            "pharmacy": last_o["pharmacy"], "cadence_days": cadence, "last_bought": dates[-1].isoformat(),
            "due_on": date.fromordinal(due).isoformat(), "days_left": days_left, "status": status,
            "source": f"from your orders: {last_it['name']} bought at {last_o['pharmacy']} on {bought} "
                      f"(about every {cadence} days)",
        })
    predictions.sort(key=lambda p: p["days_left"])
    return ToolResult({"as_of": ctx.today.isoformat(), "predictions": predictions,
                       "method": "median gap between this customer's own past purchases"},
                      endpoint=f"GET /v1/customers/{{id}}/orders")


@tool("connect_pharmacist", "care", "core",
      "Open a chat with a pharmacist: dose questions (C4), anything the rules route to a human.",
      {"properties": {**MEMBER, "summary": {"type": "string"}, "question": {"type": "string"}},
       "required": ["summary"]},
      tables=["pharmacist_requests", "pharmacist_messages"])
async def connect_pharmacist(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "POST", "/v1/pharmacist/requests", write=True, idempotent=False,
                    json={"customer_id": ctx.customer_id, "member_id": args.get("member_id"), "kind": "chat",
                          "summary": args["summary"], "first_message": args.get("question")})
    card = {"type": "pharmacist_chat", "request_id": res.data.get("id"), "status": "A pharmacist will reply here"}
    return ToolResult(res.data, card=card, endpoint="POST /v1/pharmacist/requests")
