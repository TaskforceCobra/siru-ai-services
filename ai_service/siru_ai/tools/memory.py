"""Memory tools: consent-checked, sourced, audited (AI plane, this service's own tables)."""
from .. import memory
from . import ToolContext, ToolResult, tool
from ._api import profile


@tool("remember", "memory", "ai",
      "Save something the customer TOLD you, only if it is useful later. Tier must match the content: "
      "health (conditions, allergies), household (family, who they care for), preference (brands, budget), "
      "profile. Platform records (prescriptions, orders, usual pharmacy) are never saved here. "
      "Health needs a granted health consent (C9); a refusal is honoured silently.",
      {"properties": {"tier": {"type": "string", "enum": ["profile", "household", "health", "preference"]},
                      "text": {"type": "string"}, "member_id": {"type": "integer"},
                      "relation": {"type": "object", "description": 'e.g. {"allergic_to": "amoxicillin"}'}},
       "required": ["tier", "text"]},
      tables=["memories", "memory_consents (read)", "memory_audit"])
async def remember(ctx: ToolContext, args: dict) -> ToolResult:
    prof = await profile(ctx)
    self_id = next((m["id"] for m in prof.get("household", []) if m["relation"] == "self"), None)
    member_id = args.get("member_id")
    member_id = None if member_id == self_id else member_id
    res = await memory.write(ctx.customer_id, args["tier"], args["text"], ctx.today,
                             member_id=member_id, relation=args.get("relation"))
    ctx.events.append({"type": "memory", "op": "write" if res["written"] else "denied", "tier": args["tier"],
                       "result": res})
    return ToolResult(res, endpoint="concierge.memories")


@tool("list_memories", "memory", "ai",
      "Everything SIRU keeps about the customer, each with its source, for 'what do you remember about me?'",
      {"properties": {}}, tables=["memories", "memory_consents", "memory_audit"])
async def list_memories(ctx: ToolContext, args: dict) -> ToolResult:
    rows = await memory.list_all(ctx.customer_id, ctx.today)
    prof = await profile(ctx)
    names = {m["id"]: m["name"] for m in prof.get("household", [])}
    consents = await memory.consents(ctx.customer_id)
    items = [{"memory_id": r["id"], "about": names.get(r["member_id"], "you") if r["member_id"] else "you",
              "tier": r["tier"], "text": r["text"], "source": r["source"],
              "keep_until": r["expires_at"].date().isoformat() if r["expires_at"] else "until you withdraw"}
             for r in rows]
    ctx.events.append({"type": "memory", "op": "view", "count": len(items)})
    card = {"type": "memories", "items": items, "consents": consents,
            "buttons": [{"label": "Forget everything", "action": "forget_all"}] if items else []}
    return ToolResult({"memories": items, "consents": consents,
                       "records_note": "Prescriptions, orders and your usual pharmacy are platform records, "
                                       "read live, not memories."}, card=card, endpoint="concierge.memories")


@tool("correct_memory", "memory", "ai", "Correct a memory the customer says is wrong.",
      {"properties": {"memory_id": {"type": "integer"}, "text": {"type": "string"},
                      "relation": {"type": "object"}}, "required": ["memory_id", "text"]},
      tables=["memories", "memory_audit"])
async def correct_memory(ctx: ToolContext, args: dict) -> ToolResult:
    res = await memory.correct(ctx.customer_id, args["memory_id"], args["text"], ctx.today, args.get("relation"))
    ctx.events.append({"type": "memory", "op": "update", "result": res})
    return ToolResult(res, endpoint="concierge.memories")


@tool("forget", "memory", "ai", "Delete one memory, every memory of a tier, or everything, when the customer asks.",
      {"properties": {"memory_id": {"type": "integer"},
                      "tier": {"type": "string", "enum": ["profile", "household", "health", "preference"]},
                      "everything": {"type": "boolean"}}},
      tables=["memories", "memory_audit"])
async def forget(ctx: ToolContext, args: dict) -> ToolResult:
    res = await memory.forget(ctx.customer_id, ctx.today, memory_id=args.get("memory_id"), tier=args.get("tier"),
                              everything=bool(args.get("everything")))
    ctx.events.append({"type": "memory", "op": "forget", "result": res})
    return ToolResult(res, endpoint="concierge.memories")
