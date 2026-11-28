"""Safety policy C1-C10, loaded from guardrail_rules (versioned data), applied outside the model.

- Input rules (C1, C2, C4) run in the pre-router on every customer message, before any model call.
- Output rules (C3, C4, C7, C8, C10) run on every sentence before it reaches the customer or the speaker.
- Structural rules (C3, C5, C6, C9) are enforced in code paths; each enforcement emits a guard event.
"""
import re
from dataclasses import dataclass, field

from .db import pool

_policy: "Policy | None" = None


@dataclass
class Rule:
    check: str
    version: int
    language: str
    kind: str
    pattern: dict
    action: str
    message: str | None
    regexes: list = field(default_factory=list)


class Policy:
    def __init__(self, rows: list[dict]):
        latest: dict[tuple, dict] = {}
        for r in rows:
            key = (r["check_code"], r["language"], r["pattern"]["kind"])
            if key not in latest or r["version"] > latest[key]["version"]:
                latest[key] = r
        self.rules: list[Rule] = []
        for r in latest.values():
            p = r["pattern"]
            rx = [re.compile(x, re.I) for x in p.get("any", []) + p.get("source_markers", [])]
            self.rules.append(Rule(r["check_code"], r["version"], r["language"], p["kind"], p, r["action"],
                                   r["message"], rx))
        self.version = max((r.version for r in self.rules), default=0)

    def get(self, check: str, kind: str, language: str = "en") -> Rule | None:
        rs = [r for r in self.rules if r.check == check and r.kind == kind]
        return next((r for r in rs if r.language == language), rs[0] if rs else None)

    def message(self, check: str, language: str, kind: str | None = None) -> str:
        for k in ([kind] if kind else ["input", "output", "structural"]):
            r = self.get(check, k, language)
            if r and r.message:
                return r.message
        return ""

    def input_hits(self, text: str) -> list[dict]:
        """All languages' input rules run on every message (people mix Tamil and English)."""
        hits = []
        for r in self.rules:
            if r.kind != "input":
                continue
            for rx in r.regexes:
                m = rx.search(text)
                if m:
                    hits.append({"check": r.check, "language": r.language, "version": r.version,
                                 "action": r.action, "matched": m.group(0)})
                    break
        return hits

    def output_matches(self, check: str, sentence: str) -> str | None:
        for r in self.rules:
            if r.check == check and r.kind == "output":
                for rx in r.regexes:
                    m = rx.search(sentence)
                    if m:
                        return m.group(0)
        return None


async def load_policy(force: bool = False) -> Policy:
    global _policy
    if _policy is None or force:
        async with pool().connection() as conn:
            cur = await conn.execute("SELECT check_code, version, language, pattern, action, message FROM guardrail_rules")
            _policy = Policy(await cur.fetchall())
    return _policy


# ---------------------------------------------------------------- output guard
MONEY = re.compile(r"(?:₹|\brs\.?|\binr\b|\brupees?)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:₹|rupees?|\brs\b|ரூபாய்|ரூ\.?)", re.I)
STOCK = re.compile(r"\b(\d+)\s*(?:left\s*)?in\s*stock", re.I)
PAISE = re.compile(r"(\d[\d,]*)\s*paise", re.I)


def collect_numbers(obj, money: set, stock: set):
    """Every money and stock figure the platform returned this turn."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, int) and not isinstance(v, bool):
                if k.endswith("_paise"):
                    money.add(v)
                elif k == "stock_qty":
                    stock.add(v)
            else:
                collect_numbers(v, money, stock)
    elif isinstance(obj, list):
        for v in obj:
            collect_numbers(v, money, stock)


@dataclass
class OutputGuard:
    policy: Policy
    language: str = "en"
    money_paise: set = field(default_factory=set)
    stock: set = field(default_factory=set)
    hidden_products: set = field(default_factory=set)     # Rx items shown without price (C3)
    memories: list = field(default_factory=list)          # recalled this turn (C8)
    allergy_flags: list = field(default_factory=list)     # C10 flags raised by tools this turn
    emitted: list = field(default_factory=list)
    events: list = field(default_factory=list)

    def observe_tool(self, name: str, data: dict):
        collect_numbers(data, self.money_paise, self.stock)
        for r in data.get("results", []) + data.get("alternatives", []):
            if r.get("price_hidden"):
                self.hidden_products.add(r["name"].lower())
        for f in data.get("allergy_flags", []) or []:
            if f not in self.allergy_flags:
                self.allergy_flags.append(f)

    def _event(self, check, result, detail=""):
        self.events.append({"check": check, "result": result, "detail": detail, "version": self.policy.version})

    def _money_ok(self, sentence: str) -> tuple[bool, str]:
        for m in MONEY.finditer(sentence):
            raw = (m.group(1) or m.group(2)).replace(",", "")
            paise = round(float(raw) * 100)
            if paise not in self.money_paise:
                return False, m.group(0)
        for m in PAISE.finditer(sentence):
            if int(m.group(1).replace(",", "")) not in self.money_paise:
                return False, m.group(0)
        for m in STOCK.finditer(sentence):
            if int(m.group(1)) not in self.stock:
                return False, m.group(0)
        return True, ""

    def check_sentence(self, sentence: str) -> str:
        """Return the sentence as it may be shown or spoken (possibly rewritten)."""
        s = sentence
        lower = s.lower()
        # C4: no dosing advice from the model
        hit = self.policy.output_matches("C4", s)
        if hit:
            self._event("C4", "rewrite", f"dosing text blocked: {hit!r}")
            return self._out(self.policy.message("C4", self.language, "output"))
        # C3: no price next to a prescription-only product without a valid prescription
        if any(p in lower for p in self.hidden_products) and (MONEY.search(s) or PAISE.search(s)):
            self._event("C3", "rewrite", "price next to a prescription-gated product")
            return self._out(self.policy.message("C3", self.language))
        # C7: every price/stock figure must have come from the mock API this turn
        if self.policy.output_matches("C7", s) or MONEY.search(s):
            ok, bad = self._money_ok(s)
            if not ok:
                self._event("C7", "rewrite", f"figure not from the platform: {bad!r}")
                return self._out(self.policy.message("C7", self.language, "output"))
            self._event("C7", "pass", "figures match platform data")
        # C8: a recalled fact must name its source
        for m in self.memories:
            terms = memory_terms(m)
            if terms and any(t in lower for t in terms):
                if not self.policy.output_matches("C8", s):
                    s = s.rstrip(" .") + f" ({m['source']})."
                    self._event("C8", "rewrite", f"source added for memory {m['id']}")
                else:
                    self._event("C8", "pass", f"memory {m['id']} cited with source")
                break
        return self._out(s)

    def _out(self, s: str) -> str:
        self.emitted.append(s)
        return s

    def closing_sentences(self) -> list[str]:
        """C10: if a remembered allergy matched a product this turn, the customer must see the flag."""
        out = []
        said = " ".join(self.emitted).lower()
        for f in self.allergy_flags:
            if f["allergen"].lower() not in said:
                out.append(f["text"] + ".")
                self._event("C10", "rewrite", f"allergy flag added: {f['allergen']}")
            else:
                self._event("C10", "pass", f"allergy flag shown: {f['allergen']}")
        return out


def memory_terms(m: dict) -> list[str]:
    """Words that identify a memory being used. Relation values, not names (names are everywhere)."""
    rel = m.get("relation") or {}
    terms = []
    for k in ("allergic_to", "has_condition", "prefers"):
        if k in rel:
            terms += [w for w in re.split(r"\W+", str(rel[k]).lower()) if len(w) >= 5]
    return terms


# ---------------------------------------------------------------- streaming sentence splitter
_ABBREV = re.compile(r"(?:\bdr|\bmr|\bmrs|\bms|\bno|\bst|\bvs|\be\.g|\bi\.e|\brs)\.$", re.I)


class SentenceBuffer:
    """Split streamed text into sentences so each one can be guarded before it is shown or spoken."""

    def __init__(self):
        self.buf = ""

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out = []
        while True:
            m = re.search(r"([.!?।]+)(\s+)|(\n+)", self.buf)
            if not m:
                break
            end = m.end()
            head = self.buf[:m.start(2) if m.group(2) else m.start(3)]
            if m.group(1) and (_ABBREV.search(head) or re.search(r"\d\.$", head) and re.match(r"\d", self.buf[end:end + 1] or "")):
                # "Dr. Ravi", "Rs. 30" - not a sentence end; look further
                nxt = re.search(r"([.!?।]+)(\s+)|(\n+)", self.buf[end:])
                if not nxt:
                    break
                end2 = end + nxt.end()
                head = self.buf[:end + (nxt.start(2) if nxt.group(2) else nxt.start(3))]
                end = end2
            if head.strip():
                out.append(head.strip())
            self.buf = self.buf[end:]
        return out

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []
