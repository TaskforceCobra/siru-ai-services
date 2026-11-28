"""Rules-first pre-router (F4). Emergencies, taps, dose questions, memory controls and session-open are
decided by rules with no model call. A small classifier is used only for text the rules cannot place."""
import re
from dataclasses import dataclass, field

from .guardrails import Policy

GROUP_KEYWORDS = {
    "care": [r"\bpain\b", r"\bache", r"headache", r"fever", r"cough", r"throat", r"cold\b", r"numb", r"symptom",
             r"prescription", r"refill", r"\bbp\b", r"sugar", r"diabet", r"allerg", r"mother", r"amma", r"finished",
             r"ran out", r"running out", r"tablets?", r"medicine", r"antibiotic",
             r"வலி", r"காய்ச்சல்", r"இருமல்", r"மாத்திரை", r"தீர்ந்து", r"சுகர்", r"சர்க்கரை", r"மருந்து", r"மரத்து"],
    "commerce": [r"\badd\b", r"\bcart\b", r"\border\b", r"\bbuy\b", r"\bprice\b", r"\bcost\b", r"deliver", r"pharmacy",
                 r"\btrack\b", r"\bpay\b", r"\bupi\b", r"cheap", r"brand", r"\bors\b", r"dolo", r"strips?",
                 r"finished", r"ran out", r"\bbill\b", r"ஆர்டர்", r"வாங்க", r"தீர்ந்து", r"மாத்திரை", r"ஸ்ட்ரிப்"],
    "booking": [r"doctor", r"appointment", r"\bbook\b", r"consult", r"numb", r"டாக்டர்", r"மருத்துவர்", r"மரத்து"],
}
MEMORY_CONTROLS = [
    ("memory.list", [r"what\s*do\s*you\s*(remember|know|keep)\s*about\s*me", r"what\s*have\s*you\s*(saved|stored|kept)",
                     r"show\s*(me\s*)?(my\s*)?memor", r"என்னைப்\s*பற்றி\s*(என்ன|எதை)", r"நினைவில்\s*வைத்"]),
    ("memory.forget_all", [r"forget\s*(everything|all)", r"delete\s*(everything|all)\s*(you|about)",
                           r"எல்லாவற்றையும்\s*மறந்து"]),
    ("memory.forget_preference", [r"(delete|forget|remove|clear)\s*(all\s*)?my\s*preferences?",
                                  r"விருப்பங்களை\s*(நீக்கு|மறந்து)"]),
]


@dataclass
class Route:
    name: str                       # emergency | pharmacist | memory.* | tap | proactive | photo | agent
    groups: list[str] = field(default_factory=list)
    hits: list[dict] = field(default_factory=list)
    flags: dict = field(default_factory=dict)
    by: str = "rules"               # rules | classifier | default

    def trace(self) -> dict:
        return {"route": self.name, "groups": self.groups, "by": self.by, "flags": self.flags,
                "rule_hits": [f"{h['check']}/{h['language']} v{h['version']}: {h['matched']!r}" for h in self.hits]}


def keyword_groups(text: str) -> list[str]:
    t = text.lower()
    return [g for g, pats in GROUP_KEYWORDS.items() if any(re.search(p, t) for p in pats)]


def pre_route(kind: str, text: str | None, policy: Policy) -> Route:
    if kind == "open":
        return Route("proactive")
    if kind == "tap":
        return Route("tap")
    if kind == "photo":
        return Route("photo", groups=["care"])
    text = text or ""
    hits = policy.input_hits(text)
    checks = {h["check"] for h in hits}
    if "C1" in checks:
        return Route("emergency", hits=hits)
    low = text.lower()
    for name, pats in MEMORY_CONTROLS:
        if any(re.search(p, low) for p in pats):
            return Route(name, hits=hits)
    if "C4" in checks:
        return Route("pharmacist", hits=hits)
    flags = {}
    if "C2" in checks:
        flags["red_flag"] = next(h["matched"] for h in hits if h["check"] == "C2")
    groups = keyword_groups(text)
    if flags.get("red_flag") and "booking" not in groups:
        groups.append("booking")
    if groups:
        return Route("agent", groups=sorted(set(groups) | {"care"} if "care" in groups or flags else set(groups)),
                     hits=hits, flags=flags)
    return Route("agent", groups=[], hits=hits, flags=flags, by="classifier")  # caller runs the classifier
