"""Small SSE client for the turn endpoint (used by the eval suite and for manual checks).

    docker compose exec ai-service python -m siru_ai.client priya 2026-11-24 text "chest pain, can't breathe"
"""
import asyncio
import json
import os
import sys
import uuid

import httpx

BASE = os.environ.get("CONCIERGE_URL", "http://localhost:8080")


async def turn(customer: str, today: str, body: dict, *, timeout: float = 120) -> dict:
    """Send one turn; collect every SSE event. Returns {text, cards, events, done, error, turn_id}."""
    body = {"turn_id": f"tu_{uuid.uuid4().hex[:16]}", "trace": True, **body}
    out = {"text": "", "cards": [], "events": [], "done": None, "error": None, "turn_id": body["turn_id"]}
    headers = {"X-Customer-Id": customer, "X-Concierge-Key": os.environ["CONCIERGE_API_KEY"], "X-Siru-Today": today}
    async with httpx.AsyncClient(timeout=timeout) as c:
        async with c.stream("POST", f"{BASE}/v1/concierge/turn", json=body, headers=headers) as r:
            if r.status_code != 200:
                out["error"] = {"status": r.status_code, "body": (await r.aread()).decode()[:300]}
                return out
            event = None
            async for line in r.aiter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    out["events"].append((event, data))
                    if event == "text":
                        out["text"] += data["text"]
                    elif event == "card":
                        out["cards"].append(data["card"])
                    elif event == "done":
                        out["done"] = data
                    elif event == "error":
                        out["error"] = data
    return out


def summary(res: dict) -> str:
    lines = [f"TEXT: {res['text'].strip()}"]
    for c in res["cards"]:
        lines.append(f"CARD: {c['type']} " + json.dumps({k: v for k, v in c.items() if k not in ('type', 'audio_b64')},
                                                       ensure_ascii=False)[:240])
    for ev, d in res["events"]:
        if ev in ("router", "guard", "tool_call", "llm", "turn_end", "memory", "checkpoint", "transcript"):
            lines.append(f"  [{ev}] " + json.dumps({k: v for k, v in d.items() if k != 'type'}, ensure_ascii=False)[:220])
    if res["error"]:
        lines.append(f"ERROR: {res['error']}")
    return "\n".join(lines)


if __name__ == "__main__":
    customer, today, kind = sys.argv[1], sys.argv[2], sys.argv[3]
    arg = sys.argv[4] if len(sys.argv) > 4 else None
    body = {"kind": kind}
    if kind == "text":
        body["text"] = arg
    elif kind == "tap":
        body["tap"] = json.loads(arg)
    if len(sys.argv) > 5:
        body["thread_id"] = sys.argv[5]
    print(summary(asyncio.run(turn(customer, today, body))))
