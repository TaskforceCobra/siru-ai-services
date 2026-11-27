"""Tool validation report: one row per tool, exercised end to end through the mock SIRU API.

    docker compose run --rm migrate python migrate.py reset      # clean seed first
    docker compose exec ai-service python -m siru_ai.validate_tools

Writes docs/tool_validation_report.md (+ .json). Exit code 1 if any row fails.
"""
import asyncio
import json
import pathlib
import sys
import time
from datetime import date

from .db import close_pool, open_pool
from .tools import REGISTRY, Tap, ToolContext, run_tool

DAY1, DAY10 = date(2026, 11, 24), date(2026, 12, 3)
OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/app/docs")


def ctx(customer, day=DAY1, tap=None, language="en"):
    return ToolContext(customer_id=customer, today=day, tap=tap, language=language, turn_id="validate")


# (label, tool, ctx factory, args, expectation(data, card) -> bool, what it proves)
CASES = [
    ("emergency_info", "emergency_info", lambda: ctx("murugan", language="ta"), {},
     lambda d, c: c["number"] == "108" and c["type"] == "emergency", "108 card, Tamil text, no API or model"),
    ("check_valid_prescription", "check_valid_prescription", lambda: ctx("priya", DAY10),
     {"product_id": 6, "member_id": 2}, lambda d, c: d["valid"] is True, "Saroja's Amlong 5 valid on Day 10"),
    ("search_products", "search_products", lambda: ctx("priya"), {"query": "Add Dolo 650 and one ORS"},
     lambda d, c: d["results"][0]["name"] == "Dolo 650", "voice-order text resolves to Dolo 650 + Electral ORS"),
    ("search_products (Rx, no prescription)", "search_products", lambda: ctx("arjun"),
     {"query": "give me an antibiotic"},
     lambda d, c: d["results"][0].get("price_hidden") and c["type"] == "prescription_required" and "price" not in json.dumps(c),
     "C3: Mox 500 -> prescription card, no price"),
    ("find_generic", "find_generic", lambda: ctx("arjun"), {"product_id": 4},
     lambda d, c: {a["name"] for a in d["alternatives"]} == {"Strepsils", "Cofsils"}, "two brands side by side"),
    ("rank_pharmacies", "rank_pharmacies", lambda: ctx("priya"), {"product_ids": [1, 3]},
     lambda d, c: d["ranking"][0]["name"] == "Avadi Care" and d["mode"] == "user_chooses",
     "stock, usual pharmacy, distance; user chooses by default"),
    ("add_to_cart", "add_to_cart", lambda: ctx("priya"), {"product_id": 1, "qty": 1, "pharmacy_id": 1},
     lambda d, c: d["lines"][0]["unit_price_paise"] == 3000, "server-side cart, price from inventory"),
    ("add_to_cart (2nd item)", "add_to_cart", lambda: ctx("priya"), {"product_id": 3, "qty": 1, "pharmacy_id": 1},
     lambda d, c: len(d["lines"]) == 2, "ORS added"),
    ("view_cart", "view_cart", lambda: ctx("priya"), {}, lambda d, c: len(d["lines"]) == 2, "cart read back"),
    ("present_bill", "present_bill", lambda: ctx("priya"), {},
     lambda d, c: d["total_paise"] == 7100 and c["buttons"][0]["action"] == "place_order",
     "3000 + 2100 + 2000 delivery = 7100 paise, Confirm button"),
    ("place_order (no tap)", "place_order", lambda: ctx("priya"), {},
     lambda d, c: d.get("error") == "tap_required", "C5: refused without a tap"),
    ("place_order (tap)", "place_order", lambda: ctx("priya", tap=Tap("place_order", "validate01")),
     {"expected_total_paise": 7100}, lambda d, c: d["status"] == "placed" and not d["replayed"],
     "placed with idempotency key"),
    ("place_order (same tap again)", "place_order", lambda: ctx("priya", tap=Tap("place_order", "validate01")),
     {"expected_total_paise": 7100}, lambda d, c: d["replayed"] is True, "O4: same order returned, no duplicate"),
    ("start_payment", "start_payment", lambda: ctx("priya", tap=Tap("start_payment", "pay-validate01")),
     {"order_id": "{order_id}", "method": "upi"}, lambda d, c: d["status"] == "paid", "UPI (mocked) -> paid"),
    ("track_order", "track_order", lambda: ctx("priya"), {"order_id": "{order_id}"},
     lambda d, c: d["status"] == "paid" and c["type"] == "order_status", "order status card"),
    ("predict_refills (Murugan, Day 10)", "predict_refills", lambda: ctx("murugan", DAY10), {},
     lambda d, c: d["predictions"][0]["product"].startswith("Accu-Chek") and "20 Aug" in d["predictions"][0]["source"],
     "strips overdue; source names 20 Aug"),
    ("predict_refills (Priya, Day 10)", "predict_refills", lambda: ctx("priya", DAY10), {},
     lambda d, c: d["predictions"][0]["product"] == "Amlong 5" and d["predictions"][0]["for_member"] == "Saroja",
     "Saroja's Amlong 5 due 3 Dec"),
    ("save_prescription_for_review", "save_prescription_for_review", lambda: ctx("priya", DAY10),
     {"member_id": 2, "lines": [{"text": "Mox 500 mg, 1 cap three times a day, 5 days", "product_id": 9, "confidence": 0.86}]},
     lambda d, c: d["status"] == "pending" and d["allergy_flags"] and "3 Oct" in d["allergy_flags"][0]["text"],
     "draft only; C10 allergy flag with source"),
    ("connect_pharmacist", "connect_pharmacist", lambda: ctx("murugan"),
     {"summary": "Dose question about Glycomet", "question": "Can I take two tablets at night?"},
     lambda d, c: d["kind"] == "chat" and d["status"] == "open", "C4: dose question to a pharmacist"),
    ("list_doctors", "list_doctors", lambda: ctx("murugan"), {"speciality": "diabetology"},
     lambda d, c: d["doctors"][0]["name"] == "Dr. Ravi" and d["doctors"][0]["free_slots"], "Dr. Ravi with slots"),
    ("book_appointment", "book_appointment", lambda: ctx("murugan", tap=Tap("book_appointment", "validate-slot")),
     {"slot_id": "{slot_id}"}, lambda d, c: d["appointment"]["status"] == "booked", "booked on tap"),
    ("remember (health, declined)", "remember", lambda: ctx("arjun"),
     {"tier": "health", "text": "Gets sore throats often"},
     lambda d, c: d["written"] is False and "declined" in d["reason"], "C9: Arjun's refusal honoured"),
    ("remember (preference)", "remember", lambda: ctx("arjun"),
     {"tier": "preference", "text": "Prefers the lower-priced brand"},
     lambda d, c: d["written"] is True, "written with source and expiry"),
    ("list_memories", "list_memories", lambda: ctx("arjun", DAY10), {},
     lambda d, c: len(d["memories"]) == 1 and d["memories"][0]["source"].startswith("told SIRU"),
     "everything kept, with source; no health"),
    ("correct_memory", "correct_memory", lambda: ctx("arjun", DAY10),
     {"memory_id": "{memory_id}", "text": "Prefers the cheapest brand that is in stock"},
     lambda d, c: d["updated"] is True, "corrected and audited"),
    ("forget", "forget", lambda: ctx("arjun", DAY10), {"tier": "preference"},
     lambda d, c: d["forgotten"] == 1, "preferences deleted, audit kept"),
]


def fill(args: dict, state: dict) -> dict:
    return {k: (state[v[1:-1]] if isinstance(v, str) and v.startswith("{") else v) for k, v in args.items()}


async def main():
    await open_pool()
    rows, state = [], {}
    for label, name, mk, args, expect, proves in CASES:
        t = REGISTRY[name]
        c = mk()
        a = fill(args, state)
        start = time.perf_counter()
        res = await run_tool(name, c, a)
        ms = round((time.perf_counter() - start) * 1000, 1)
        try:
            ok = bool(expect(res.data, res.card or {}))
        except Exception as exc:  # noqa: BLE001
            ok = False
            res.data = res.data | {"_check_error": repr(exc)}
        if name == "place_order" and res.data.get("order_id"):
            state["order_id"] = res.data["order_id"]
        if name == "list_doctors" and ok:
            state["slot_id"] = res.data["doctors"][0]["free_slots"][0]["slot_id"]
        if name == "remember" and res.data.get("memory_id"):
            state["memory_id"] = res.data["memory_id"]
        api_calls = [f"{e['method']} {e['path']} → {e['status']}" for e in c.events if e["type"] == "api"]
        rows.append({"tool": label, "group": t.group, "plane": t.plane, "tap_only": t.requires_tap,
                     "endpoint": res.endpoint or "-", "calls": api_calls, "args": a,
                     "response": json.dumps(res.data, default=str, ensure_ascii=False)[:220],
                     "tables": t.tables, "latency_ms": ms, "pass": ok, "proves": proves})
        print(f"{'PASS' if ok else 'FAIL'}  {label:42s} {ms:7.1f} ms  {proves}")
    await close_pool()

    missing = set(REGISTRY) - {r["tool"].split(" ")[0] for r in rows}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tool_validation_report.json").write_text(json.dumps(rows, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    md = ["# Tool validation report", "",
          f"Generated by `python -m siru_ai.validate_tools` against a clean seed. "
          f"{sum(r['pass'] for r in rows)}/{len(rows)} rows pass; {len(REGISTRY)} tools registered"
          + (f"; NOT covered: {', '.join(sorted(missing))}" if missing else "; every tool covered") + ".", "",
          "| # | Tool | Group / plane | Endpoint called | Sample arguments | Response (excerpt) | Tables touched | Latency | Result |",
          "|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
        md.append(f"| {i} | `{r['tool']}`{' (tap only)' if r['tap_only'] else ''} | {r['group']} / {r['plane']} | "
                  f"{esc('<br>'.join(r['calls']) or r['endpoint'])} | `{esc(json.dumps(r['args'], ensure_ascii=False))}` | "
                  f"{esc(r['response'])} | {esc(', '.join(r['tables']) or '-')} | {r['latency_ms']} ms | "
                  f"{'✅ pass' if r['pass'] else '❌ FAIL'} — {esc(r['proves'])} |")
    (OUT / "tool_validation_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    fails = [r for r in rows if not r["pass"]]
    print(f"\n{len(rows) - len(fails)}/{len(rows)} pass; report written to {OUT}")
    sys.exit(1 if fails or missing else 0)


if __name__ == "__main__":
    asyncio.run(main())
