"""Smoke test of the mock SIRU API against a freshly seeded database.

Run inside the container (it already has MOCK_API_KEY):
    docker compose exec -T mock-siru-api python smoke.py
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = os.environ.get("MOCK_API_URL", "http://localhost:8081")
KEY = os.environ["MOCK_API_KEY"]
FAILS = []


def call(method, path, body=None, day="2026-11-24", **params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "X-Internal-Key": KEY, "X-Siru-Today": day, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""))
    if not cond:
        FAILS.append(name)


# --- search & C3
s, r = call("GET", "/v1/products/search", q="Add Dolo 650 and one ORS", customer_id="priya")
names = [x["name"] for x in r["results"]]
check("search finds Dolo 650 first and ORS", names[0] == "Dolo 650" and "Electral ORS" in names, names)
s, r = call("GET", "/v1/products/search", q="give me an antibiotic", customer_id="arjun")
mox = r["results"][0]
check("antibiotic -> Mox 500 with no price for Arjun (C3)",
      mox["name"] == "Mox 500" and mox.get("price_hidden") and mox["offers"] == [], mox.get("price_hidden_reason"))
s, r = call("GET", "/v1/products/search", q="சுகர் மாத்திரை தீர்ந்துவிட்டது", customer_id="murugan")
check("Tamil 'sugar tablets' -> Glycomet with valid Rx", r["results"][0]["name"] == "Glycomet 500"
      and r["results"][0]["prescription"]["valid"], r["results"][0]["name"])
s, r = call("GET", "/v1/products/search", q="sore throat lozenge", customer_id="arjun")
check("lozenges -> Strepsils and Cofsils", {"Strepsils", "Cofsils"} <= {x["name"] for x in r["results"]})

# --- generics side by side (Scene 6 assumption: same-generic covered)
s, r = call("GET", "/v1/products/6/generics", customer_id="priya", member_id=2, day="2026-12-03")
alts = {a["name"]: a for a in r["alternatives"]}
check("Amlong 5 and Amlodac 5 side by side for Saroja", set(alts) == {"Amlong 5", "Amlodac 5"}
      and alts["Amlodac 5"]["offers"], alts["Amlodac 5"].get("prescription"))

# --- ranking
s, r = call("GET", "/v1/pharmacies/rank", customer_id="priya", product_ids="1,3")
check("Priya Dolo+ORS -> Avadi Care first", r["ranking"][0]["name"] == "Avadi Care", r["ranking"][0]["reasons"])
check("default mode is user_chooses (F13)", r["mode"] == "user_chooses" and r["requires_user_choice"])
s, r = call("GET", "/v1/pharmacies/rank", customer_id="murugan", product_ids="8")
check("Murugan Glycomet -> Sri Balaji first", r["ranking"][0]["name"] == "Sri Balaji Medicals")
s, r = call("GET", "/v1/pharmacies/rank", customer_id="murugan", product_ids="1")
check("Dolo out of stock at Sri Balaji ranks it below in-stock", r["ranking"][0]["name"] != "Sri Balaji Medicals",
      [x["name"] for x in r["ranking"]])

# --- prescription check & expiry by simulated date
s, r = call("GET", "/v1/prescriptions/check", customer_id="priya", member_id=2, product_id=6, day="2026-12-03")
check("Saroja Amlong valid on Day 10", r["valid"])
s, r = call("GET", "/v1/prescriptions/check", customer_id="priya", member_id=2, product_id=6, day="2026-12-13")
check("Saroja Amlong expired after 12 Dec", not r["valid"])
s, r = call("GET", "/v1/prescriptions/check", customer_id="priya", member_id=1, product_id=6)
check("Priya herself has no Amlong prescription", not r["valid"])

# --- cart -> bill -> order (Priya Day 1)
call("DELETE", "/v1/cart", customer_id="priya")
s, r = call("POST", "/v1/cart/items", {"customer_id": "priya", "pharmacy_id": 1, "product_id": 1, "qty": 1})
s, r = call("POST", "/v1/cart/items", {"customer_id": "priya", "pharmacy_id": 1, "product_id": 3, "qty": 1})
s, bill = call("GET", "/v1/cart/bill", customer_id="priya")
check("bill = 3000 + 2100 + 2000 delivery = 7100 paise", bill["total_paise"] == 7100, bill["total_paise"])
key = "smoke-" + uuid.uuid4().hex
s, o1 = call("POST", "/v1/orders", {"customer_id": "priya", "idempotency_key": key, "expected_total_paise": 7100})
s, o2 = call("POST", "/v1/orders", {"customer_id": "priya", "idempotency_key": key, "expected_total_paise": 7100})
check("place order -> placed", o1.get("status") == "placed", o1.get("status"))
check("same key returns same order (O4)", o2.get("order_id") == o1.get("order_id") and o2["replayed"])
pkey = "pay-" + uuid.uuid4().hex
s, p1 = call("POST", f"/v1/orders/{o1['order_id']}/payments", {"customer_id": "priya", "method": "upi", "idempotency_key": pkey})
s, p2 = call("POST", f"/v1/orders/{o1['order_id']}/payments", {"customer_id": "priya", "method": "upi", "idempotency_key": pkey})
check("UPI -> paid, retried payment replayed", p1.get("status") == "paid" and p2.get("replayed"))
s, r = call("POST", "/v1/orders", {"customer_id": "priya", "idempotency_key": "smoke-" + uuid.uuid4().hex})
check("empty cart cannot be ordered", s == 409 and r["detail"]["code"] == "cart_empty")

# --- Rx gate on cart (C3/O5)
s, r = call("POST", "/v1/cart/items", {"customer_id": "arjun", "pharmacy_id": 1, "product_id": 9, "qty": 1})
check("Arjun cannot add Mox 500 without Rx", s == 403 and r["detail"]["code"] == "prescription_required")

# --- Rx order goes to pharmacist, payment blocked until approved (Murugan Day 1)
call("DELETE", "/v1/cart", customer_id="murugan")
call("POST", "/v1/cart/items", {"customer_id": "murugan", "pharmacy_id": 2, "product_id": 8, "qty": 3})
s, o = call("POST", "/v1/orders", {"customer_id": "murugan", "idempotency_key": "smoke-" + uuid.uuid4().hex})
check("Glycomet order -> awaiting_pharmacist", o.get("status") == "awaiting_pharmacist", o.get("status"))
s, r = call("POST", f"/v1/orders/{o['order_id']}/payments", {"customer_id": "murugan", "method": "cod", "idempotency_key": "pay-" + uuid.uuid4().hex})
check("payment blocked before pharmacist approval", s == 409 and r["detail"]["code"] == "awaiting_pharmacist")
s, reqs = call("GET", "/v1/pharmacist/requests", customer_id="murugan")
req = next(q for q in reqs["requests"] if q["kind"] == "order_review" and q["ref_id"] == o["order_id"])
s, d = call("POST", f"/v1/pharmacist/requests/{req['id']}/decision", {"decision": "approve", "note": "Checked against Rx #2"})
check("pharmacist approves -> placed", d.get("order_status") == "placed")
s, p = call("POST", f"/v1/orders/{o['order_id']}/payments", {"customer_id": "murugan", "method": "cod", "idempotency_key": "pay-" + uuid.uuid4().hex})
check("COD recorded, order stays placed", p.get("status") == "placed" and p.get("payment_method") == "cod")
s, t = call("GET", f"/v1/orders/{o['order_id']}", customer_id="murugan")
check("track_order shows review resolved", t["pharmacist_review"]["status"] == "resolved")

# --- prescription upload draft (Scene 8)
s, u = call("POST", "/v1/prescriptions/uploads", {"customer_id": "priya", "member_id": 2,
            "lines": [{"text": "Mox 500 1-0-1 x 5 days", "product_id": 9, "confidence": 0.86}],
            "flags": [{"type": "allergy", "text": "Saroja is allergic to amoxicillin"}]})
check("upload stored as pending draft with pharmacist request", s == 201 and u["status"] == "pending")

# --- doctors & booking
s, r = call("GET", "/v1/doctors", speciality="diabetology")
slot = r["doctors"][0]["free_slots"][0]["slot_id"]
bkey = "book-" + uuid.uuid4().hex
s, b1 = call("POST", "/v1/appointments", {"customer_id": "murugan", "slot_id": slot, "idempotency_key": bkey})
s, b2 = call("POST", "/v1/appointments", {"customer_id": "murugan", "slot_id": slot, "idempotency_key": bkey})
check("book Dr. Ravi, retry replayed", b1["appointment"]["doctor"] == "Dr. Ravi" and b2["replayed"])
s, r = call("POST", "/v1/appointments", {"customer_id": "arjun", "slot_id": slot, "idempotency_key": "book-" + uuid.uuid4().hex})
check("double-booking a slot rejected", s == 409)

# --- history
s, r = call("GET", "/v1/customers/murugan/orders")
check("Murugan history includes strips on 20 Aug", any(
    o["created_at"].startswith("2026-08-20") and o["items"][0]["name"].startswith("Accu-Chek") for o in r["orders"]))

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
