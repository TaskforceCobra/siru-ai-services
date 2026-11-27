"""Commerce tools: catalogue, generics, pharmacy ranking, server-side cart, bill, order, payment, tracking.

C7/O3: every number shown comes from the mock API response; this layer never computes a price.
C5/O1: place_order and start_payment are tap-only; the model cannot call them.
"""
import uuid

from .. import memory
from . import ToolContext, ToolResult, tool
from ._api import api, member_ids_for

MEMBER = {"member_id": {"type": "integer", "description": "household member it is for; omit for the customer"}}


def new_card_id() -> str:
    return uuid.uuid4().hex[:12]


def rx_card(product: dict, member_name: str | None) -> dict:
    """C3: the prescription card. Deliberately carries no price, stock or pharmacy."""
    return {"type": "prescription_required", "product_id": product["product_id"], "product": product["name"],
            "generic_name": product["generic_name"], "for_member": member_name,
            "message": "This medicine needs a valid prescription.",
            "buttons": [{"label": "Upload prescription", "action": "upload_prescription"},
                        {"label": "Talk to a pharmacist", "action": "connect_pharmacist"}]}


async def _allergy_flags(ctx, member_id, products):
    ids, member = await member_ids_for(ctx, member_id)
    hits = await memory.allergy_conflicts(ctx.customer_id, ids, products)
    if hits:
        ctx.events.append({"type": "memory", "op": "allergy_flag", "matches": len(hits)})
    return [{"product_id": h["product_id"], "allergen": h["allergen"],
             "text": f"{member.get('name', 'You')} is allergic to {h['allergen']} — {h['source']}"} for h in hits]


@tool("search_products", "commerce", "core",
      "Search the catalogue (English or Tamil words). Rx items without a valid prescription come back with NO price.",
      {"properties": {"query": {"type": "string"}, **MEMBER}, "required": ["query"]},
      tables=["products", "inventory", "pharmacies", "prescriptions", "customers"])
async def search_products(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/products/search",
                    params={"q": args["query"], "customer_id": ctx.customer_id, "member_id": args.get("member_id")})
    results = res.data.get("results", [])
    flags = await _allergy_flags(ctx, args.get("member_id"), results) if results else []
    data = res.data | {"allergy_flags": flags}
    card = None
    gated = [r for r in results if r.get("price_hidden")]
    if gated and gated[0] is results[0]:
        card = rx_card(gated[0], res.data.get("for_member", {}).get("name"))
    return ToolResult(data, card=card, endpoint="GET /v1/products/search")


@tool("find_generic", "commerce", "core",
      "Same-generic alternatives with prices side by side. Show them; never swap one in for the customer.",
      {"properties": {"product_id": {"type": "integer"}, **MEMBER}, "required": ["product_id"]},
      tables=["products", "inventory", "pharmacies", "prescriptions"])
async def find_generic(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", f"/v1/products/{args['product_id']}/generics",
                    params={"customer_id": ctx.customer_id, "member_id": args.get("member_id")})
    alts = res.data.get("alternatives", [])
    card = {"type": "side_by_side", "generic_name": res.data.get("generic_name"),
            "for_member": res.data.get("for_member", {}).get("name"),
            "items": [{"product_id": a["product_id"], "name": a["name"], "pack": a["pack"],
                       "price_hidden": a.get("price_hidden", False),
                       "offers": [{"pharmacy_id": o["pharmacy_id"], "pharmacy": o["pharmacy"],
                                   "price_paise": o["price_paise"], "in_stock": o["in_stock"]} for o in a["offers"]]}
                      for a in alts]} if alts else None
    return ToolResult(res.data, card=card, endpoint="GET /v1/products/{id}/generics")


@tool("rank_pharmacies", "commerce", "core",
      "Rank pharmacies for these products: all in stock, then usual pharmacy, then distance. "
      "Price, rewards and margin are never inputs (O6).",
      {"properties": {"product_ids": {"type": "array", "items": {"type": "integer"}},
                      "mode": {"type": "string", "enum": ["user_chooses", "siru_picks"]}},
       "required": ["product_ids"]},
      tables=["pharmacies", "inventory", "customers"])
async def rank_pharmacies(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/pharmacies/rank",
                    params={"customer_id": ctx.customer_id, "product_ids": ",".join(map(str, args["product_ids"])),
                            "mode": args.get("mode")})
    card = None
    if res.ok and res.data["requires_user_choice"]:
        card = {"type": "pharmacy_choice", "card_id": new_card_id(), "rule": res.data["ranking_rule"],
                "options": [{"pharmacy_id": r["pharmacy_id"], "name": r["name"], "reasons": r["reasons"],
                             "all_in_stock": r["all_in_stock"], "rank": r["rank"]} for r in res.data["ranking"]]}
    return ToolResult(res.data, card=card, endpoint="GET /v1/pharmacies/rank")


@tool("add_to_cart", "commerce", "core",
      "Add or set a product's quantity in the server-side cart (qty 0 removes). Preparing a cart is allowed; "
      "placing it is not (C6).",
      {"properties": {"product_id": {"type": "integer"}, "qty": {"type": "integer", "minimum": 0, "maximum": 20},
                      "pharmacy_id": {"type": "integer"}, **MEMBER,
                      "replace_cart": {"type": "boolean", "description": "start a fresh cart at this pharmacy"}},
       "required": ["product_id", "qty", "pharmacy_id"]},
      tables=["orders (status cart)", "inventory", "prescriptions"])
async def add_to_cart(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "POST", "/v1/cart/items", write=True,
                    json={"customer_id": ctx.customer_id, "for_member_id": args.get("member_id"),
                          "pharmacy_id": args["pharmacy_id"], "product_id": args["product_id"],
                          "qty": args["qty"], "replace_cart": bool(args.get("replace_cart"))})
    return ToolResult(res.data, endpoint="POST /v1/cart/items")


@tool("view_cart", "commerce", "core", "Show the server-side cart.",
      {"properties": {**MEMBER}}, tables=["orders (status cart)", "products"])
async def view_cart(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/cart", params={"customer_id": ctx.customer_id,
                                                     "for_member_id": args.get("member_id")})
    return ToolResult(res.data, endpoint="GET /v1/cart")


def bill_card(bill: dict) -> dict:
    card_id = new_card_id()
    rx = bill.get("needs_pharmacist_review")
    return {"type": "bill", "card_id": card_id, "pharmacy": bill["pharmacy"], "for_member": bill.get("for_member"),
            "lines": bill["lines"], "subtotal_paise": bill["subtotal_paise"], "delivery_paise": bill["delivery_paise"],
            "total_paise": bill["total_paise"], "needs_pharmacist_review": rx,
            "note": "A pharmacist checks prescription items before payment." if rx else None,
            "buttons": [{"label": "Confirm order", "action": "place_order", "card_id": card_id,
                         "payload": {"for_member_id": (bill.get("for_member") or {}).get("id"),
                                     "expected_total_paise": bill["total_paise"]}}]}


@tool("present_bill", "commerce", "core",
      "Get the bill (items, delivery, total) from the platform and show it with a Confirm button. "
      "The order is placed only if the customer taps Confirm.",
      {"properties": {**MEMBER}}, tables=["orders (status cart)", "inventory", "pharmacies", "products"])
async def present_bill(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", "/v1/cart/bill", params={"customer_id": ctx.customer_id,
                                                          "for_member_id": args.get("member_id")})
    card = bill_card(res.data) if res.ok else None
    return ToolResult(res.data, card=card, endpoint="GET /v1/cart/bill")


def order_card(order: dict, payment_card_id: str | None = None) -> dict:
    status = order["status"]
    card = {"type": "order_status", "card_id": f"order-{order['order_id']}", "order_id": order["order_id"],
            "status": status, "pharmacy": order["pharmacy"], "for_member": order.get("for_member"),
            "total_paise": order["total_paise"], "payment_method": order.get("payment_method"),
            "lines": order["lines"], "buttons": []}
    if status == "placed" and not order.get("payment_method"):
        pid = payment_card_id or new_card_id()
        card["buttons"] = [
            {"label": "Pay with UPI", "action": "start_payment", "card_id": pid,
             "payload": {"order_id": order["order_id"], "method": "upi"}},
            {"label": "Cash on delivery", "action": "start_payment", "card_id": pid,
             "payload": {"order_id": order["order_id"], "method": "cod"}}]
    return card


@tool("place_order", "commerce", "core",
      "TAP ONLY. Place the cart as an order with an idempotency key derived from the tapped card.",
      {"properties": {**MEMBER, "expected_total_paise": {"type": "integer"}}},
      tables=["orders", "inventory", "prescriptions", "pharmacist_requests"], requires_tap=True)
async def place_order(ctx: ToolContext, args: dict) -> ToolResult:
    key = f"order-{ctx.tap.card_id}"
    res = await api(ctx, "POST", "/v1/orders", write=True, idempotent=True,
                    json={"customer_id": ctx.customer_id, "for_member_id": args.get("member_id"),
                          "idempotency_key": key, "expected_total_paise": args.get("expected_total_paise")})
    card = order_card(res.data, payment_card_id=f"pay-{ctx.tap.card_id}") if res.ok else None
    return ToolResult(res.data | {"idempotency_key": key}, card=card, endpoint="POST /v1/orders")


@tool("start_payment", "commerce", "core",
      "TAP ONLY. Pay for a placed order: UPI (mocked) or cash on delivery.",
      {"properties": {"order_id": {"type": "integer"}, "method": {"type": "string", "enum": ["upi", "cod"]}},
       "required": ["order_id", "method"]},
      tables=["payments", "orders"], requires_tap=True)
async def start_payment(ctx: ToolContext, args: dict) -> ToolResult:
    key = f"{ctx.tap.card_id}-{args['method']}"
    res = await api(ctx, "POST", f"/v1/orders/{args['order_id']}/payments", write=True, idempotent=True,
                    json={"customer_id": ctx.customer_id, "method": args["method"], "idempotency_key": key})
    card = order_card(res.data) if res.ok else None
    return ToolResult(res.data | {"idempotency_key": key}, card=card, endpoint="POST /v1/orders/{id}/payments")


@tool("track_order", "commerce", "core", "Current status of an order; the UI updates the order card in place.",
      {"properties": {"order_id": {"type": "integer"}}, "required": ["order_id"]},
      tables=["orders", "payments", "pharmacist_requests"])
async def track_order(ctx: ToolContext, args: dict) -> ToolResult:
    res = await api(ctx, "GET", f"/v1/orders/{args['order_id']}", params={"customer_id": ctx.customer_id})
    return ToolResult(res.data, card=order_card(res.data) if res.ok else None, endpoint="GET /v1/orders/{id}")
