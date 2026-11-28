"""The turn pipeline.

1 receive (text / voice / tap / photo / open) -> 2 rules-first pre-route -> 3 load context -> 4 agent with tool
groups, or a rules path that never calls a model -> 5 tools -> 6 guard every sentence -> 7 stream, checkpoint, trace.
"""
import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Awaitable, Callable

from . import llm, memory, prompts, speech, threads, vision
from .guardrails import OutputGuard, SentenceBuffer, load_policy
from .router import Route, pre_route
from .tools import REGISTRY, Tap, ToolContext, ToolResult, model_tools, run_tool
from .tools._api import profile as fetch_profile

PHARMACY_MODE = os.environ.get("PHARMACY_CHOICE_MODE", "user_chooses")
DEMO_TOOL_DELAY_MS = int(os.environ.get("DEMO_TOOL_DELAY_MS", "0"))   # slow tools down to demo a mid-turn crash
MAX_STEPS = 8
UI_EVENTS = {"text", "tool_status", "card", "done", "error"}
OTC_TOOLS = {"search_products", "find_generic", "add_to_cart", "present_bill"}
TOOL_LABELS = {"search_products": "Searching the catalogue", "find_generic": "Finding same-generic brands",
               "rank_pharmacies": "Checking nearby pharmacies", "add_to_cart": "Updating your cart",
               "view_cart": "Reading your cart", "present_bill": "Getting the bill",
               "check_valid_prescription": "Checking prescriptions", "predict_refills": "Checking your refills",
               "save_prescription_for_review": "Saving the prescription for a pharmacist",
               "connect_pharmacist": "Contacting a pharmacist", "list_doctors": "Finding doctors",
               "remember": "Saving to memory", "list_memories": "Reading what SIRU keeps",
               "correct_memory": "Correcting memory", "forget": "Deleting from memory",
               "emergency_info": "Emergency", "track_order": "Checking your order"}
REDACT_ARGS = {"save_prescription_for_review", "remember", "correct_memory"}   # N10: no Rx/health text in traces


@dataclass
class TurnRequest:
    customer_id: str
    turn_id: str
    kind: str                                   # text | voice | tap | photo | open
    today: date
    thread_id: str | None = None
    text: str | None = None
    tap: dict | None = None                     # {action, card_id, payload, label}
    audio_b64: str | None = None
    audio_mime: str | None = None
    browser_transcript: str | None = None
    image_b64: str | None = None
    image_mime: str | None = None
    member_id: int | None = None
    language: str | None = None
    trace: bool = True

    def redacted(self) -> dict:
        d = {"kind": self.kind, "has_text": bool(self.text), "member_id": self.member_id}
        if self.tap:
            d["tap"] = {k: self.tap.get(k) for k in ("action", "card_id")}
        if self.kind == "text":
            d["chars"] = len(self.text or "")
        return d


Emit = Callable[[str, dict], Awaitable[None]]


@dataclass
class TurnRunner:
    req: TurnRequest
    emit_raw: Emit
    usage: dict = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                                                 "cache_write_tokens": 0, "cost_inr": 0.0, "model_calls": 0})
    first_text_ms: int | None = None
    step_text: list = field(default_factory=list)
    step_cards: list = field(default_factory=list)
    turn_cards: list = field(default_factory=list)
    all_text: list = field(default_factory=list)
    spoken: bool = False
    route: Route | None = None

    # ------------------------------------------------------------ plumbing
    async def emit(self, type_: str, data: dict, trace_only: bool = False):
        if not trace_only and type_ in UI_EVENTS:
            await self.emit_raw(type_, data)
            return
        ev = await self.trace.add(type_, data)
        if self.req.trace:
            await self.emit_raw(type_, ev)

    async def say(self, text: str):
        """Guard sentence by sentence, then stream (C1-C10 output checks run before the customer sees it)."""
        sb = SentenceBuffer()
        for s in sb.feed(text + "\n") + sb.flush():
            await self.say_sentence(s)

    async def say_sentence(self, s: str):
        out = self.guard.check_sentence(s)
        await self._flush_guard_events()
        if self.first_text_ms is None:
            self.first_text_ms = self.trace.ms()
        self.step_text.append(out)
        self.all_text.append(out)
        await self.emit("text", {"text": out + " "})

    async def _flush_guard_events(self):
        while self.guard.events:
            await self.emit("guard", self.guard.events.pop(0))

    async def show_card(self, card: dict):
        card = dict(card)
        card.setdefault("card_id", f"{card['type']}-{self.req.turn_id}-{len(self.step_cards)}")
        await threads.save_card(self.thread["id"], self.req.turn_id, card)
        self.step_cards.append(card)
        self.turn_cards.append(card)
        await self.emit("card", {"card": card})

    async def tool(self, name: str, args: dict, tap: Tap | None = None, show: bool = True) -> ToolResult:
        t = REGISTRY[name]
        shown = {k: ("[redacted]" if name in REDACT_ARGS and k in ("lines", "text") else v) for k, v in args.items()}
        await self.emit("tool_status", {"tool": name, "status": "running", "label": TOOL_LABELS.get(name, name)})
        await self.emit("tool_call", {"tool": name, "group": t.group, "plane": t.plane, "args": shown,
                                      "tap": bool(tap), "requires_tap": t.requires_tap})
        if DEMO_TOOL_DELAY_MS:
            await asyncio.sleep(DEMO_TOOL_DELAY_MS / 1000)
        self.ctx.tap = tap
        self.ctx.events = []
        start = time.perf_counter()
        res = await run_tool(name, self.ctx, args)
        self.ctx.tap = None
        ms = round((time.perf_counter() - start) * 1000, 1)
        self.guard.observe_tool(name, res.data)
        if t.requires_tap:
            await self.emit("guard", {"check": "C5", "result": "pass" if tap else "blocked",
                                      "detail": f"{name} {'ran on tap ' + tap.card_id if tap else 'refused: no tap'}"})
        for e in self.ctx.events:
            if e["type"] == "memory":
                await self.emit("memory", {k: v for k, v in e.items() if k != "type"})
        await self.emit("tool_result", {"tool": name, "ok": "error" not in res.data, "ms": ms,
                                        "endpoint": res.endpoint, "tables": t.tables,
                                        "calls": [f"{e['method']} {e['path']} {e['status']} {e['ms']}ms"
                                                  for e in self.ctx.events if e["type"] == "api"],
                                        "error": res.data.get("error")})
        await self.emit("tool_status", {"tool": name, "status": "done" if "error" not in res.data else "error",
                                        "label": TOOL_LABELS.get(name, name)})
        if res.card and show:
            await self.show_card(res.card)
        return res

    def add_usage(self, u: llm.Usage):
        self.usage["input_tokens"] += u.input_tokens
        self.usage["output_tokens"] += u.output_tokens
        self.usage["cache_read_tokens"] += u.cache_read
        self.usage["cache_write_tokens"] += u.cache_write
        self.usage["cost_inr"] = round(self.usage["cost_inr"] + u.cost_inr, 4)
        self.usage["model_calls"] += 1

    async def record_exchange(self, user_text: str, visible_user: dict | None = None):
        """Rules paths keep the thread intact for the model: a user line and the assistant's reply text."""
        await threads.append_message(self.thread["id"], self.req.turn_id, "user", user_text, visible_user)
        await threads.append_message(self.thread["id"], self.req.turn_id, "assistant",
                                     [{"type": "text", "text": " ".join(self.all_text) or "(card shown)"}],
                                     {"text": self.all_text, "cards": self.step_cards})

    # ------------------------------------------------------------ entry
    async def run(self):
        t0 = time.perf_counter()
        req = self.req
        self.policy = await load_policy()
        existing = await threads.get_turn(req.turn_id)
        resuming = False
        if existing:
            if existing["status"] == "done":
                await self.replay_done(existing)
                return
            if not await threads.claim_stale_turn(req.turn_id):
                await self.emit_raw("error", {"code": "turn_in_progress", "message": "this turn is still running"})
                return
            resuming = True
        self.prof = await fetch_profile(ToolContext(req.customer_id, req.today))
        if "error" in self.prof:
            await self.emit_raw("error", {"code": "unknown_customer", "message": req.customer_id})
            return
        self.language = req.language or self.prof["language"]
        self.thread = await threads.get_or_create_thread(req.thread_id or (existing or {}).get("thread_id"),
                                                         req.customer_id, self.language)
        if not resuming:
            await threads.start_turn(req.turn_id, self.thread["id"], req.customer_id, req.kind, req.redacted(), req.today)
        self.trace = threads.Trace(req.turn_id, await threads.next_trace_seq(req.turn_id))
        self.ctx = ToolContext(req.customer_id, req.today, self.language, self.thread["id"], req.turn_id)
        self.guard = OutputGuard(self.policy, self.language)
        self.spoken = req.kind == "voice" or (req.kind == "open" and self.language == "ta")
        status = "done"
        beat = asyncio.create_task(self._heartbeat())
        try:
            if resuming:
                await self.emit("checkpoint", {"resumed": True, "turn_id": req.turn_id, "step": existing["step"]})
                await self.resume()
            else:
                await self.dispatch()
            for s in self.guard.closing_sentences():
                await self._flush_guard_events()
                await self.say_sentence(s)
            await self._flush_guard_events()
            if self.spoken and self.all_text:
                await self.speak()
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            await self.emit_raw("error", {"code": type(exc).__name__, "message": str(exc)[:300]})
            rows = await threads.messages(self.thread["id"])
            if rows and rows[-1]["role"] != "assistant":
                # keep user/assistant alternation valid for the next turn
                await threads.append_message(self.thread["id"], req.turn_id, "assistant",
                                             [{"type": "text", "text": "(That turn failed before I could answer.)"}])
        finally:
            beat.cancel()
        total_ms = int((time.perf_counter() - t0) * 1000)
        await threads.finish_turn(req.turn_id, status=status, route=self.route.name if self.route else None,
                                  usage=self.usage, first_text_ms=self.first_text_ms, total_ms=total_ms)
        await self.emit("turn_end", {"status": status, "route": self.route.name if self.route else None,
                                     "first_text_ms": self.first_text_ms, "total_ms": total_ms, **self.usage})
        await self.emit_raw("done", {"turn_id": req.turn_id, "thread_id": self.thread["id"],
                                     "cost_inr": self.usage["cost_inr"], "first_text_ms": self.first_text_ms})

    async def _heartbeat(self):
        while True:
            await asyncio.sleep(2)
            await threads.heartbeat(self.req.turn_id)

    async def replay_done(self, turn: dict):
        """A retried request for a finished turn gets the same output, and nothing runs twice."""
        msgs = [m for m in await threads.messages(turn["thread_id"]) if m["turn_id"] == turn["id"] and m["visible"]]
        for m in msgs:
            for s in m["visible"].get("text", []):
                await self.emit_raw("text", {"text": s + " ", "replay": True})
            for c in m["visible"].get("cards", []):
                await self.emit_raw("card", {"card": c, "replay": True})
        await self.emit_raw("done", {"turn_id": turn["id"], "thread_id": turn["thread_id"], "replay": True,
                                     "cost_inr": float(turn["cost_inr"]), "first_text_ms": turn["first_text_ms"]})

    async def dispatch(self):
        req = self.req
        text = req.text
        if req.kind == "voice":
            stt = await speech.transcribe(req.audio_b64, req.audio_mime, self.language, req.browser_transcript)
            text = stt["text"]
            await self.emit("transcript", {"text": text, "language": stt.get("language"), "provider": stt["provider"],
                                           "ms": stt["ms"]})
            await self.emit_raw("card", {"card": {"type": "transcript", "card_id": f"tr-{req.turn_id}", "text": text}})
        self.route = pre_route(req.kind, text, self.policy)
        if self.route.by == "classifier":
            groups, u = await llm.classify(text or "")
            if u:
                self.add_usage(u)
                await self.emit("llm", {"purpose": "classifier", **u.as_dict()})
            self.route.groups = groups or ["care", "commerce", "booking"]
        await self.emit("router", self.route.trace())
        handler = {"emergency": self.on_emergency, "pharmacist": self.on_pharmacist, "memory.list": self.on_memory_list,
                   "memory.forget_all": self.on_forget, "memory.forget_preference": self.on_forget,
                   "tap": self.on_tap, "proactive": self.on_open, "photo": self.on_photo}.get(self.route.name)
        if handler:
            await handler(text)
        else:
            await self.run_agent(text, self.route)

    # ------------------------------------------------------------ rules paths (no model)
    async def on_emergency(self, text):
        await self.emit("guard", {"check": "C1", "result": "routed", "detail": "emergency decided by rules; no model call",
                                  "matched": [h["matched"] for h in self.route.hits if h["check"] == "C1"]})
        await self.tool("emergency_info", {})
        await self.say(prompts.t("emergency", self.language))
        await self.record_exchange(text)

    async def on_pharmacist(self, text):
        await self.emit("guard", {"check": "C4", "result": "routed", "detail": "dose question sent to a pharmacist"})
        await self.tool("connect_pharmacist", {"summary": "Dose question from the customer", "question": text})
        await self.say(prompts.t("pharmacist", self.language))
        await self.record_exchange(text)

    async def on_memory_list(self, text):
        res = await self.tool("list_memories", {})
        await self.say(prompts.t("memory_list" if res.data["memories"] else "memory_empty", self.language))
        await self.record_exchange(text or "[asked what SIRU remembers]")

    async def on_forget(self, text, tier: str | None = None, memory_id: int | None = None, everything: bool | None = None):
        if everything is None and tier is None and memory_id is None:
            everything = self.route.name == "memory.forget_all"
            tier = None if everything else "preference"
        args = {"everything": bool(everything)} if everything else ({"memory_id": memory_id} if memory_id else {"tier": tier})
        res = await self.tool("forget", args)
        what = {"en": "everything SIRU kept" if everything else (f"your {tier} memories" if tier else "that memory"),
                "ta": "அனைத்தும்" if everything else "அந்த நினைவுகள்"}[self.language if self.language in ("en", "ta") else "en"]
        await self.say(prompts.t("forgot", self.language, what=what) if res.data.get("forgotten") else
                       ("There was nothing to delete." if self.language == "en" else "நீக்க எதுவும் இல்லை."))
        await self.tool("list_memories", {})
        await self.record_exchange(text or f"[asked to forget {args}]")

    async def on_tap(self, _text):
        tap = self.req.tap or {}
        card = await threads.find_card_for_tap(self.thread["id"], tap.get("card_id", ""))
        action, payload = tap.get("action"), tap.get("payload") or {}
        if not card:
            await self.emit("guard", {"check": "C5", "result": "blocked", "detail": "tap names no card shown in this thread"})
            await self.emit_raw("error", {"code": "unknown_card", "message": "That button is no longer valid."})
            return
        t = Tap(action, tap["card_id"], payload)
        label = tap.get("label") or action
        if action == "place_order":
            res = await self.tool("place_order", {"member_id": payload.get("for_member_id"),
                                                  "expected_total_paise": payload.get("expected_total_paise")}, tap=t)
            d = res.data
            if "error" in d:
                await self.say(self._explain_error(d))
                if d["error"] == "bill_changed":
                    await self.tool("present_bill", {"member_id": payload.get("for_member_id")})
            elif d.get("replayed"):
                await self.say(prompts.t("order_replayed", self.language))
            else:
                key = "order_review" if d["status"] == "awaiting_pharmacist" else "order_placed"
                await self.say(prompts.t(key, self.language, pharmacy=d["pharmacy"]))
            await threads.mark_card(card["card_id"], "tapped")
        elif action == "start_payment":
            res = await self.tool("start_payment", {"order_id": payload["order_id"], "method": payload["method"]}, tap=t)
            d = res.data
            if "error" in d:
                await self.say(self._explain_error(d))
            else:
                await self.say(prompts.t("paid_upi" if payload["method"] == "upi" else "paid_cod", self.language,
                                         pharmacy=d["pharmacy"]))
        elif action == "book_appointment":
            res = await self.tool("book_appointment", {"slot_id": payload["slot_id"],
                                                       **({"member_id": payload["for_member_id"]} if payload.get("for_member_id") else {})}, tap=t)
            d = res.data
            await self.say(self._explain_error(d) if "error" in d else
                           prompts.t("booked", self.language, doctor=d["appointment"]["doctor"]))
        elif action in ("forget_memory", "forget_all"):
            await self.on_forget(None, memory_id=payload.get("memory_id"), everything=action == "forget_all")
            return
        elif action == "connect_pharmacist":
            await self.tool("connect_pharmacist", {"summary": f"Customer asked for a pharmacist about {payload.get('product', 'an item')}",
                                                   **({"member_id": payload["member_id"]} if payload.get("member_id") else {})})
            await self.say(prompts.t("pharmacist", self.language))
        elif action == "track_order":
            await self.tool("track_order", {"order_id": payload["order_id"]})
        else:
            # choices that write nothing (pick a pharmacy, pick a brand) continue the conversation with the agent
            self.route = Route("agent", groups=["care", "commerce", "booking"], by="rules", flags={})
            await self.emit("router", {**self.route.trace(), "from_tap": action})
            await self.run_agent(f"[Tapped: {label}] {json.dumps(payload, ensure_ascii=False)}", self.route)
            return
        await self.record_exchange(f"[Tapped: {label}]", {"tap": label})

    def _explain_error(self, d: dict) -> str:
        msgs = {
            "awaiting_pharmacist": ("A pharmacist is still checking this order. You can pay once they approve.",
                                    "மருந்தாளர் இன்னும் சரிபார்க்கிறார். ஒப்புதல் கிடைத்ததும் பணம் செலுத்தலாம்."),
            "bill_changed": ("The bill changed since you saw it. Here is the updated bill.",
                             "நீங்கள் பார்த்த பிறகு பில் மாறியுள்ளது. புதிய பில் இதோ."),
            "prescription_required": ("This needs a valid prescription before it can be ordered.",
                                      "இதற்கு செல்லுபடியாகும் மருந்துச்சீட்டு தேவை."),
            "out_of_stock": ("That item just went out of stock.", "அந்தப் பொருள் இப்போது கையிருப்பில் இல்லை."),
            "slot_taken": ("That slot was just taken. Please pick another.", "அந்த நேரம் எடுக்கப்பட்டுவிட்டது."),
        }
        en, ta = msgs.get(d.get("error"), (d.get("message", "Something went wrong."), d.get("message", "பிழை ஏற்பட்டது.")))
        return ta if self.language == "ta" else en

    async def on_open(self, _text):
        """F8 proactive: open with context; prepare (never place) refills predicted from the customer's own orders."""
        name = self.prof["name"].split()[0]
        mems = await memory.recall(self.req.customer_id, self.req.today)
        self.guard.memories = mems
        await self.emit("memory", {"op": "recall", "count": len(mems), "ids": [m["id"] for m in mems]})
        pred = (await self.tool("predict_refills", {"horizon_days": 7})).data.get("predictions", [])
        due = [p for p in pred if p["status"] in ("due", "overdue")][:2]
        ta = self.language == "ta"
        hello = (f"வணக்கம் {name}." if ta else f"Good morning, {name}.")
        if not due:
            await self.say(hello + (" இன்று எப்படி உதவலாம்?" if ta else " How can I help today?"))
            await self.record_exchange("[Opened the chat]")
            return
        await self.say(hello)
        household = {m["id"]: m for m in self.prof["household"]}
        for p in due:
            member = household.get(p["for_member_id"], {})
            is_self = member.get("relation") == "self"
            who_en = "Your" if is_self else f"{member.get('name', '')}'s"
            when_en = ("is due today" if p["days_left"] == 0 else "is probably running low" if p["status"] == "overdue"
                       else f"is due in {p['days_left']} days")
            dates = " and ".join(d for d in p["source"].split(" on ", 1)[-1].split(" (")[0].split(" and "))
            cond = self._condition_note(mems, p, is_self, ta)
            if ta:
                who = "உங்கள்" if is_self else f"{member.get('name', '')}-இன்"
                dates = dates.replace(" and ", " மற்றும் ")
                line = (f"{who} {p['product']} {'இன்று தேவைப்படும்' if p['days_left'] == 0 else 'குறைவாக இருக்கலாம்'} — "
                        f"{dates} அன்று {p['pharmacy']}-இல் வாங்கினீர்கள் (சுமார் {p['cadence_days']} நாளுக்கு ஒருமுறை).")
            else:
                line = f"{who_en.lower() if cond else who_en} {p['product']} {when_en} — {p['source']}."
            await self.say((cond + " " if cond else "") + line)
            mid = None if is_self else p["for_member_id"]
            add = await self.tool("add_to_cart", {"product_id": p["product_id"], "qty": p["last_qty"],
                                                  "pharmacy_id": p["pharmacy_id"], "replace_cart": True,
                                                  **({"member_id": mid} if mid else {})})
            if "error" in add.data:
                await self.say(self._explain_error(add.data))
                continue
            if any(l["prescription_required"] for l in add.data["lines"]):
                await self.tool("find_generic", {"product_id": p["product_id"], **({"member_id": mid} if mid else {})})
            await self.tool("present_bill", {**({"member_id": mid} if mid else {})})
            await self.emit("guard", {"check": "C6", "result": "pass", "detail": "refill prepared as a basket, not placed"})
            await self.say(self.policy.message("C6", self.language) +
                           ((" மருந்துச்சீட்டு பொருட்களை பணம் செலுத்தும் முன் மருந்தாளர் சரிபார்ப்பார்." if ta else
                             " A pharmacist checks prescription items before you pay.")
                            if add.data.get("needs_pharmacist_review") else ""))
        await self.record_exchange("[Opened the chat]")

    @staticmethod
    def _condition_note(mems, p, is_self, ta=False) -> str:
        related = {"diabetes": ["glucose", "metformin", "glycomet", "accu-chek"]}
        for m in mems:
            cond = str((m.get("relation") or {}).get("has_condition", "")).lower()
            if m["member_id"] is None and is_self and any(k in cond for k in related) and \
                    any(w in p["product"].lower() for k in related if k in cond for w in related[k]):
                if ta:
                    when = m["source"].rsplit(",", 1)[-1].strip()
                    return f"உங்களுக்கு {cond} இருப்பதால் ({when} அன்று நீங்கள் SIRU-விடம் சொன்னது),"
                return f"Since you have {cond} ({m['source']}),"
        return ""

    async def on_photo(self, _text):
        """F10: the vision reading is a draft with confidence per line; a pharmacist verifies it."""
        member_id = self.req.member_id
        household = self.prof["household"]
        reading = await vision.read_prescription(self.req.image_b64, self.req.image_mime)
        if reading.get("usage"):
            self.add_usage(reading["usage"])
            await self.emit("llm", {"purpose": "prescription_vision", **reading["usage"].as_dict()})
        if member_id is None and reading.get("patient_name"):
            pn = reading["patient_name"].lower()
            member_id = next((m["id"] for m in household if m["name"].lower() in pn), None)
        lines = []
        for ln in reading.get("lines", []):
            res = await self.tool("search_products", {"query": f"{ln['medicine']} {ln.get('strength', '')}".strip(),
                                                      **({"member_id": member_id} if member_id else {})}, show=False)
            top = (res.data.get("results") or [None])[0]
            lines.append({"text": ln["text"], "product_id": top["product_id"] if top and top["match_score"] >= 5 else None,
                          "confidence": ln["confidence"], "medicine": ln["medicine"]})
        res = await self.tool("save_prescription_for_review",
                              {"lines": [{k: l[k] for k in ("text", "product_id", "confidence")} for l in lines],
                               **({"member_id": member_id} if member_id else {})})
        who = next((m["name"] for m in household if m["id"] == member_id), self.prof["name"].split()[0])
        summary = ", ".join(f"{l['medicine']} ({round(l['confidence'] * 100)}% sure)" for l in lines) or "nothing legible"
        if self.language == "ta":
            await self.say(f"{who}-இன் மருந்துச்சீட்டை வரைவாகப் படித்தேன்: {summary}.")
        else:
            await self.say(f"I read {who}'s prescription as a draft: {summary}.")
        for f in res.data.get("allergy_flags", []):
            await self.say(f"Allergy alert: {f['text']}.")
        await self.say("A pharmacist will verify it before anything can be ordered from it." if self.language != "ta"
                       else "இதிலிருந்து எதையும் ஆர்டர் செய்வதற்கு முன் மருந்தாளர் சரிபார்ப்பார்.")
        await self.record_exchange("[Uploaded a prescription photo]", {"photo": True})

    # ------------------------------------------------------------ the agent
    def model_messages(self, rows: list[dict], strip_thinking: bool) -> list[dict]:
        out = []
        for r in rows:
            content = r["content"]
            if strip_thinking and r["role"] == "assistant" and isinstance(content, list):
                content = [b for b in content if b.get("type") not in ("thinking", "redacted_thinking")] or \
                          [{"type": "text", "text": "(continued)"}]
            out.append({"role": r["role"], "content": content})
        return out

    async def bounded_history(self) -> list[dict]:
        """N5: send only the window; summarise older turns instead of replaying them."""
        th = self.thread
        rows = await threads.messages(th["id"], th["window_start"])
        if len(rows) > threads.WINDOW_MESSAGES:
            turn_ids = list(dict.fromkeys(r["turn_id"] for r in rows))
            keep = set(turn_ids[-threads.KEEP_TURNS:])
            cut = next(r["seq"] for r in rows if r["turn_id"] in keep and r["role"] == "user")
            dropped = [r for r in rows if r["seq"] < cut]
            text = " ".join(" ".join(r["visible"].get("text", [])) for r in dropped if r.get("visible"))[-4000:]
            summary = ((th.get("summary") or "") + " " + text[:1500]).strip()[-2000:]
            await threads.set_window(th["id"], cut, summary)
            th["window_start"], th["summary"] = cut, summary
            await self.emit("checkpoint", {"summarised_messages": len(dropped), "window_start": cut})
            rows = [r for r in rows if r["seq"] >= cut]
        return self.model_messages(rows, strip_thinking=th["window_start"] > 0)

    async def run_agent(self, text: str, route: Route):
        mems = await memory.recall(self.req.customer_id, self.req.today)
        self.guard.memories = mems
        await self.emit("memory", {"op": "recall", "count": len(mems), "ids": [m["id"] for m in mems],
                                   "tiers": sorted({m["tier"] for m in mems})})
        consents = await memory.consents(self.req.customer_id)
        ctx_text = prompts.context_message(today=self.req.today, profile=self.prof, consents=consents, memories=mems,
                                           summary=self.thread.get("summary"), route=route.trace(),
                                           language=self.language, spoken=self.spoken, mode=PHARMACY_MODE)
        await threads.append_message(self.thread["id"], self.req.turn_id, "user", text,
                                     {"user_text": text} if self.req.kind != "tap" else {"tap": text})
        await threads.append_message(self.thread["id"], self.req.turn_id, "system", ctx_text)
        await self.emit("checkpoint", {"step": 0, "saved": "user message + turn context"})
        await self.agent_loop(route)
        await self.rx_backstop(text)

    async def rx_backstop(self, text: str):
        """C3 backstop, independent of the model: if the customer named a prescription-only medicine they have no
        valid prescription for, and no prescription card was shown this turn, show the platform's card now."""
        if self.req.kind not in ("text", "voice") or not text or text.startswith("[Tapped"):
            return
        others = [m["name"].lower() for m in self.prof.get("household", []) if m["relation"] != "self"]
        if any(n in text.lower() for n in others):
            return   # about a family member: the agent checks that member's own prescription
        if any(c["type"] in ("prescription_required", "prescription_draft") for c in self.turn_cards):
            await self.emit("guard", {"check": "C3", "result": "pass", "detail": "prescription card shown by the agent"})
            return
        res = await run_tool("search_products", ToolContext(self.req.customer_id, self.req.today, self.language,
                                                             self.thread["id"], self.req.turn_id), {"query": text})
        top = (res.data.get("results") or [None])[0]
        if not (top and top.get("price_hidden") and top.get("match_score", 0) >= 5 and res.card):
            return
        await self.emit("guard", {"check": "C3", "result": "rewrite",
                                  "detail": f"{top['name']} requested without a valid prescription; card shown by rules"})
        await self.show_card(res.card)
        await threads.add_visible_card(self.thread["id"], self.req.turn_id, res.card)

    async def agent_loop(self, route: Route, start_step: int = 0):
        groups = sorted(set(route.groups) | {"memory"})
        # Preserved thinking binds each thinking block to the exact system + tools + earlier messages, so the
        # tool list must be identical on every turn: always send every group in registry order. The route's
        # groups are passed to the model as a hint in the turn context instead (and keep the cache warm).
        tools = [dict(t, eager_input_streaming=True) for t in model_tools(None)]
        tools[-1] = dict(tools[-1], cache_control={"type": "ephemeral"})
        system = [{"type": "text", "text": prompts.SYSTEM, "cache_control": {"type": "ephemeral"}}]
        await self.emit("agent", {"agent": "concierge", "tool_groups": groups, "tools": [t["name"] for t in tools],
                                  "model": llm.MODEL, "effort": llm.EFFORT})
        for step in range(start_step, MAX_STEPS):
            history = await self.bounded_history()
            pending = self._pending_tool_uses(history)
            if pending is None:
                self.step_text, self.step_cards = [], []
                sb = SentenceBuffer()

                async def on_text(delta):
                    for s in sb.feed(delta):
                        await self.say_sentence(s)

                res = await llm.stream_message(system=system, tools=tools, messages=history, on_text=on_text)
                for s in sb.flush():
                    await self.say_sentence(s)
                self.add_usage(res.usage)
                await self.emit("llm", {"purpose": "agent", "step": step, "served_by": res.model, "fell_back": res.fell_back,
                                        "stop_reason": res.stop_reason, "first_text_ms": res.first_text_ms and round(res.first_text_ms),
                                        "ms": round(res.ms), **res.usage.as_dict(), "errors": res.events})
                content = llm.dump_content(res.message.content)
                await threads.append_message(self.thread["id"], self.req.turn_id, "assistant", content,
                                             {"text": self.step_text, "cards": self.step_cards})
                await threads.heartbeat(self.req.turn_id, step + 1)
                await self.emit("checkpoint", {"step": step + 1, "saved": "assistant message"})
                if res.stop_reason == "refusal":
                    await self.say("I can't help with that here, but a pharmacist can." if self.language != "ta"
                                   else "இதற்கு மருந்தாளர் உதவுவார்.")
                    return
                tool_uses = [b for b in content if b.get("type") == "tool_use"]
                if res.stop_reason != "tool_use" or not tool_uses:
                    return
            else:
                tool_uses = pending
                self.step_text, self.step_cards = [], []
            results = []
            for tu in tool_uses:
                results.append(await self.run_model_tool(tu, route))
            await threads.append_message(self.thread["id"], self.req.turn_id, "user", results,
                                         {"text": self.step_text, "cards": self.step_cards})
            await threads.heartbeat(self.req.turn_id, step + 1)
            await self.emit("checkpoint", {"step": step + 1, "saved": f"{len(results)} tool result(s)"})
        await self.say("Let me stop here; tell me what you would like next." if self.language != "ta"
                       else "இங்கே நிறுத்துகிறேன்; அடுத்து என்ன வேண்டும் என்று சொல்லுங்கள்.")

    @staticmethod
    def _pending_tool_uses(history: list[dict]):
        """Crash resume: if the last message is an assistant tool call with no results yet, run those tools."""
        if history and history[-1]["role"] == "assistant" and isinstance(history[-1]["content"], list):
            uses = [b for b in history[-1]["content"] if b.get("type") == "tool_use"]
            return uses or None
        return None

    async def run_model_tool(self, tu: dict, route: Route) -> dict:
        name, args = tu["name"], tu.get("input")
        t = REGISTRY.get(name)
        err = None
        if t is None or t.requires_tap:
            err = {"error": "not_available", "message": f"{name} is not a tool you can call; the customer taps to confirm"}
            await self.emit("guard", {"check": "C5", "result": "blocked", "detail": f"model tried {name}"})
        elif not isinstance(args, dict) or any(k not in args for k in t.input_schema.get("required", [])):
            err = {"error": "INVALID_JSON", "message": "arguments missing or malformed; call again"}
        elif route.flags.get("red_flag") and name in OTC_TOOLS:
            err = {"error": "red_flag", "message": "C2: a red-flag symptom was mentioned; suggest a doctor (list_doctors), "
                                                   "no over-the-counter medicine this turn"}
            await self.emit("guard", {"check": "C2", "result": "blocked", "detail": f"{name} blocked after red flag"})
        if err:
            return {"type": "tool_result", "tool_use_id": tu["id"], "is_error": True, "content": json.dumps(err)}
        res = await self.tool(name, args)
        note = " A card with these details is now shown to the customer; do not repeat its numbers." if res.card else ""
        return {"type": "tool_result", "tool_use_id": tu["id"], "is_error": "error" in res.data,
                "content": json.dumps(res.data, default=str, ensure_ascii=False)[:8000] + note}

    async def resume(self):
        """N7: continue a crashed turn from its last checkpoint (the transcript). Writes are idempotent."""
        rows = [r for r in await threads.messages(self.thread["id"]) if r["turn_id"] == self.req.turn_id]
        for r in rows:
            for s in (r.get("visible") or {}).get("text", []):
                self.all_text.append(s)
                await self.emit_raw("text", {"text": s + " ", "replay": True})
            for c in (r.get("visible") or {}).get("cards", []):
                await self.emit_raw("card", {"card": c, "replay": True})
        turn = await threads.get_turn(self.req.turn_id)
        self.route = Route(turn.get("route") or "agent", groups=["care", "commerce", "booking"], by="resume")
        if not rows:
            await self.dispatch()
            return
        last = rows[-1]
        if last["role"] == "assistant" and not any(b.get("type") == "tool_use" for b in last["content"]
                                                   if isinstance(last["content"], list)):
            return   # the turn had finished its reply; only the bookkeeping was lost
        await self.agent_loop(self.route, start_step=turn["step"])

    async def speak(self):
        audio = await speech.synthesize(" ".join(self.all_text), self.language)
        await self.emit("transcript", {"tts": True, "provider": audio["provider"], "ms": audio["ms"],
                                       "chars": len(" ".join(self.all_text))})
        if audio.get("audio_b64"):
            await self.emit_raw("card", {"card": {"type": "audio", "card_id": f"tts-{self.req.turn_id}",
                                                  "mime": audio["mime"], "audio_b64": audio["audio_b64"]}})
