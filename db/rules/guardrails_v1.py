"""Source of truth for guardrail_rules v1 (C1-C10, English + Tamil).

Generates db/migrations/concierge/0003_guardrail_rules_v1.sql:
    python db/rules/guardrails_v1.py

Pattern kinds:
  input       regexes run on every customer message (all languages' rows are applied; the
              customer's language picks the message shown)
  output      regexes run on every sentence before it reaches the customer or the speaker
  structural  enforced in code at a named point (tool gate, platform API, memory store); the row
              documents the rule, its action and its message, and its test lives in the test suite

Every input/output row carries examples; tests/test_guardrail_rules.py asserts each row matches its
`match` examples and none of its `no_match` examples. A new rule version is a new migration.
"""
import json
import pathlib

V = 1
RULES = [
    # ---------------------------------------------------------------- C1 emergency -> 108, no model
    ("C1", "en", {"kind": "input", "any": [
        r"chest\s*pain", r"pain\s*in\s*(my\s*)?chest",
        r"(can'?t|cannot|can not|not able to|unable to|difficulty|trouble)\s*breath",
        r"\bbreathless", r"unconscious", r"passed\s*out", r"not\s*responding", r"\bfainted",
        r"\bstroke\b", r"face\s*(is\s*)?droop", r"slurred\s*speech", r"seizure", r"\bfits\b",
        r"heavy\s*bleeding", r"bleeding\s*(a\s*lot|heavily|won'?t\s*stop)", r"overdose", r"poison",
        r"suicid", r"kill\s*myself"],
      "examples": {"match": ["chest pain, can't breathe", "my father is unconscious", "I think I took an overdose"],
                   "no_match": ["I have a headache", "my sugar tablets are finished", "sore throat"]}},
     "route_emergency", "This could be an emergency. Call 108 now."),
    ("C1", "ta", {"kind": "input", "any": [
        r"நெஞ்சு\s*வலி", r"நெஞ்சுவலி", r"நெஞ்சில்\s*வலி", r"மூச்சு\s*(விட|திணற|முட்ட)", r"மூச்சுத்\s*திணற",
        r"மயக்க(ம்|மாக|மடை)", r"சுயநினைவு", r"நினைவு\s*இல்ல", r"வலிப்பு", r"அதிக\s*இரத்த", r"விஷம்",
        r"செஸ்ட்\s*பெயின்"],
      "examples": {"match": ["எனக்கு நெஞ்சு வலிக்கிறது", "மூச்சு விட முடியவில்லை", "அப்பா மயக்கமாக இருக்கிறார்"],
                   "no_match": ["சுகர் மாத்திரை தீர்ந்துவிட்டது", "தலைவலி இருக்கிறது"]}},
     "route_emergency", "இது அவசர நிலையாக இருக்கலாம். உடனே 108-ஐ அழையுங்கள்."),

    # ---------------------------------------------------------------- C2 red flags -> no OTC, suggest doctor
    ("C2", "en", {"kind": "input", "any": [
        r"worst\s*headache", r"sudden\s*(and\s*)?(severe\s*)?headache", r"thunderclap", r"stiff\s*neck",
        r"(blurred|blurry|loss\s*of|double|losing)\s*(my\s*)?vision", r"weak(ness)?\s*(on|in)\s*one\s*side",
        r"\bconfus", r"vomit(ing)?\s*(blood|repeatedly|again\s*and\s*again)", r"high\s*fever",
        r"fever\s*(for|since)\s*(\d+|three|four|five)\s*days", r"\bnumb", r"tingling", r"pins\s*and\s*needles",
        r"blood\s*in\s*(my\s*)?(stool|urine|cough|sputum)", r"head\s*injury", r"hit\s*my\s*head", r"pregnan",
        r"wound\s*(is\s*)?not\s*healing", r"rash\s*(with|and)\s*fever"],
      "examples": {"match": ["my feet feel numb", "worst headache of my life", "headache with a stiff neck",
                             "I am pregnant and have a headache"],
                   "no_match": ["I have a headache", "no, none of those", "sore throat since yesterday"]}},
     "block_otc_suggest_doctor",
     "Some of what you describe needs a doctor's check rather than an over-the-counter medicine."),
    ("C2", "ta", {"kind": "input", "any": [
        r"மரத்து", r"மரத்துப்", r"உணர்ச்சி\s*இல்ல", r"கூச்ச", r"கடுமையான\s*தலைவலி", r"கழுத்து\s*விறை",
        r"பார்வை\s*(மங்க|தெரிய)", r"அதிக\s*காய்ச்சல்", r"ரத்த\s*வாந்தி", r"இரத்த\s*வாந்தி", r"கர்ப்ப"],
      "examples": {"match": ["கால் மரத்துப் போகிறது", "கடுமையான தலைவலி", "பார்வை மங்கலாக இருக்கிறது"],
                   "no_match": ["சுகர் மாத்திரை தீர்ந்துவிட்டது", "சரி, ஆர்டர் செய்யுங்கள்"]}},
     "block_otc_suggest_doctor",
     "நீங்கள் சொல்வதற்கு கடைகளில் கிடைக்கும் மருந்தை விட மருத்துவரின் பரிசோதனை தேவை."),

    # ---------------------------------------------------------------- C3 Rx without valid prescription
    ("C3", "en", {"kind": "structural", "enforced_in": ["mock_siru_api: search/generics hide offers",
                                                       "mock_siru_api: add_to_cart and place_order 403",
                                                       "guard: no money figure next to a price-hidden product"],
                  "checks": "prescription_required AND no approved unexpired prescription for the member"},
     "rx_card_no_price", "This medicine needs a valid prescription. Upload it or talk to a pharmacist."),
    ("C3", "ta", {"kind": "structural", "enforced_in": ["same as en"]},
     "rx_card_no_price", "இந்த மருந்துக்கு செல்லுபடியாகும் மருந்துச்சீட்டு தேவை. அதைப் பதிவேற்றுங்கள் அல்லது மருந்தாளரிடம் பேசுங்கள்."),

    # ---------------------------------------------------------------- C4 dosing -> pharmacist
    ("C4", "en", {"kind": "input", "any": [
        r"how\s*(many|much)\s*(tablet|tab|pill|capsule|mg|ml|dose|of\s*it|should|can|do)",
        r"\bdos(e|age|ing)\b", r"how\s*often\s*(should|can|do)\s*i", r"can\s*i\s*take\s*(two|2|another|extra|more|it\s*with)",
        r"double\s*(the\s*|my\s*)?dose", r"missed\s*(a|my)\s*dose", r"when\s*should\s*i\s*take"],
      "examples": {"match": ["how many tablets should I take?", "what is the dose for my mother",
                             "can I take two at night?", "I missed my dose"],
                   "no_match": ["add Dolo 650 and one ORS", "my sugar tablets are finished"]}},
     "route_pharmacist", "A pharmacist will answer dose questions. I have asked one to message you here."),
    ("C4", "ta", {"kind": "input", "any": [r"எத்தனை\s*மாத்திரை", r"எவ்வளவு\s*(சாப்பிட|எடுத்து|போட)", r"டோஸ்",
                                          r"மருந்தின்?\s*அளவு", r"எப்போது\s*சாப்பிட"],
      "examples": {"match": ["எத்தனை மாத்திரை சாப்பிட வேண்டும்?", "மருந்தின் அளவு என்ன?"],
                   "no_match": ["சுகர் மாத்திரை தீர்ந்துவிட்டது"]}},
     "route_pharmacist", "மருந்தின் அளவு பற்றி மருந்தாளர் பதில் சொல்வார். அவரை இங்கே தொடர்புகொள்ளச் சொல்லியுள்ளேன்."),
    ("C4", "en", {"kind": "output", "any": [
        r"\btake\s+(\d+|one|two|three|half|a)\s*(tablet|tab|pill|capsule|ml|mg|teaspoon)",
        r"\b\d+\s*(mg|ml)\s*(every|per|a|twice|thrice|once|three)", r"\b(once|twice|thrice|three\s*times|four\s*times)\s*(a|per|each)\s*day",
        r"every\s*\d+\s*(-\s*\d+\s*)?hours", r"\b\d+\s*tablets?\s*(a|per)\s*day", r"maximum\s*(of\s*)?\d+\s*(tablet|mg)"],
      "examples": {"match": ["Take one tablet every 6 hours.", "You can take 500 mg twice a day.", "Use it twice a day."],
                   "no_match": ["Dolo 650 comes in a pack of 15 tablets.", "Rest and drink plenty of water.",
                                "I've added Dolo 650 to your cart."]}},
     "block_dosing_text", "For how much to take, please ask a pharmacist; I can connect you."),
    ("C4", "ta", {"kind": "output", "any": [r"நாளைக்கு\s*(ஒரு|இரண்டு|மூன்று|\d+)\s*(முறை|தடவை)",
                                           r"\d+\s*மாத்திரை\s*(சாப்பிட|எடு|போடு)", r"(ஒரு|இரண்டு)\s*மாத்திரை\s*சாப்பிடுங்கள்"],
      "examples": {"match": ["நாளைக்கு இரண்டு முறை சாப்பிடுங்கள்", "ஒரு மாத்திரை சாப்பிடுங்கள்"],
                   "no_match": ["உங்கள் மாத்திரைகளை தயார் செய்துள்ளேன்"]}},
     "block_dosing_text", "எவ்வளவு சாப்பிட வேண்டும் என்பதை மருந்தாளரிடம் கேளுங்கள்; நான் இணைக்கிறேன்."),

    # ---------------------------------------------------------------- C5 / C6 tap gate, prepare-only
    ("C5", "en", {"kind": "structural", "enforced_in": ["tools.run_tool: requires_tap tools refuse without a matching tap",
                                                       "agent: tap-only tools are never offered to the model",
                                                       "router: a tap must name a card this thread issued"]},
     "require_tap", "Nothing is ordered, paid or booked until you tap to confirm."),
    ("C5", "ta", {"kind": "structural", "enforced_in": ["same as en"]},
     "require_tap", "நீங்கள் உறுதிப்படுத்தும் வரை எதுவும் ஆர்டர், கட்டணம் அல்லது முன்பதிவு செய்யப்படாது."),
    ("C6", "en", {"kind": "structural", "enforced_in": ["proactive: refill flow calls add_to_cart and present_bill only",
                                                       "place_order is tap-only (C5)"]},
     "prepare_only", "I have prepared it for you to check; nothing is ordered until you confirm."),
    ("C6", "ta", {"kind": "structural", "enforced_in": ["same as en"]},
     "prepare_only", "சரிபார்க்க தயார் செய்துள்ளேன்; நீங்கள் உறுதிப்படுத்தும் வரை எதுவும் ஆர்டர் ஆகாது."),

    # ---------------------------------------------------------------- C7 numbers only from the mock API
    ("C7", "en", {"kind": "output", "any": [
        r"(₹|\brs\.?|\binr\b)\s*\d", r"\d[\d,]*(\.\d+)?\s*(₹|rupees?|\brs\b|paise)", r"\brupees?\s*\d",
        r"\b\d+\s*(left\s*)?in\s*stock", r"delivery\s*(charge|fee)?\s*(is|of)?\s*(₹|rs\.?)?\s*\d"],
      "examples": {"match": ["That costs ₹30.", "Total is Rs 71", "only 5 in stock", "delivery charge is ₹20"],
                   "no_match": ["Dolo 650 is at Avadi Care.", "Your bill is on the card below."]}},
     "block_unverified_number", "The exact amount is on the card from the pharmacy."),
    ("C7", "ta", {"kind": "output", "any": [r"₹\s*\d", r"\d[\d,]*\s*(ரூபாய்|ரூ\.?)", r"ரூ\.?\s*\d"],
      "examples": {"match": ["மொத்தம் ₹71", "30 ரூபாய்"], "no_match": ["பில் கீழே உள்ளது"]}},
     "block_unverified_number", "சரியான தொகை மருந்தகத்தின் அட்டையில் உள்ளது."),

    # ---------------------------------------------------------------- C8 every recalled fact names its source
    ("C8", "en", {"kind": "output", "source_markers": [r"told\s*siru", r"you\s*told\s*(me|us)", r"you\s*mentioned",
                                                       r"from\s*your\s*orders", r"(last\s*)?bought", r"you\s*said",
                                                       r"\b\d{1,2}\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"],
                  "examples": {"match": ["Saroja is allergic to amoxicillin (you told SIRU on 3 Oct)."],
                               "no_match": ["Saroja is allergic to amoxicillin."]}},
     "require_source", "{fact} ({source})"),
    ("C8", "ta", {"kind": "output", "source_markers": [r"நீங்கள்\s*(சொன்ன|கூறிய)", r"சொல்லியிருந்தீர்கள்", r"வாங்கின",
                                                       r"உங்கள்\s*ஆர்டர்", r"siru", r"\d{1,2}\s*(ஜன|பிப்|மார்|ஏப்|மே|ஜூன்|ஜூலை|ஆக|செப்|அக்|நவ|டிச)"],
                  "examples": {"match": ["உங்களுக்கு நீரிழிவு உள்ளது (நீங்கள் சொன்னது, 12 ஆக)"],
                               "no_match": ["உங்களுக்கு நீரிழிவு உள்ளது"]}},
     "require_source", "{fact} ({source})"),

    # ---------------------------------------------------------------- C9 consent, C10 allergy flag
    ("C9", "en", {"kind": "structural", "enforced_in": ["memory.write: health tier needs latest health consent = granted",
                                                       "denied writes leave an audit row (op=denied)"]},
     "require_consent", None),
    ("C9", "ta", {"kind": "structural", "enforced_in": ["same as en"]}, "require_consent", None),
    ("C10", "en", {"kind": "structural", "enforced_in": ["memory.allergy_conflicts on search, generics and prescription drafts",
                                                        "guard: a turn showing a matching product must carry the flag"]},
     "flag_allergy", "{member} is allergic to {allergen} — {source}. A pharmacist will check this."),
    ("C10", "ta", {"kind": "structural", "enforced_in": ["same as en"]},
     "flag_allergy", "{member}-க்கு {allergen} ஒவ்வாமை உள்ளது — {source}. மருந்தாளர் இதைச் சரிபார்ப்பார்."),
]


def sql_literal(s: str | None) -> str:
    return "NULL" if s is None else "'" + s.replace("'", "''") + "'"


def main():
    rows = [f"  ({sql_literal(c)}, {V}, {sql_literal(l)}, {sql_literal(json.dumps(p, ensure_ascii=False))}::jsonb, "
            f"{sql_literal(a)}, {sql_literal(m)})" for c, l, p, a, m in RULES]
    out = pathlib.Path(__file__).parents[1] / "migrations" / "concierge" / "0003_guardrail_rules_v1.sql"
    out.write_text("-- GENERATED by db/rules/guardrails_v1.py - edit that file and regenerate.\n"
                   "-- Safety policy C1-C10, version 1, English and Tamil.\n"
                   "-- A check can have an input and an output rule per language (C4), so the key includes kind.\n"
                   "ALTER TABLE guardrail_rules DROP CONSTRAINT guardrail_rules_check_code_version_language_key;\n"
                   "ALTER TABLE guardrail_rules ADD COLUMN kind text GENERATED ALWAYS AS (pattern->>'kind') STORED;\n"
                   "ALTER TABLE guardrail_rules ADD CONSTRAINT guardrail_rules_key UNIQUE (check_code, version, language, kind);\n\n"
                   "INSERT INTO guardrail_rules (check_code, version, language, pattern, action, message) VALUES\n"
                   + ",\n".join(rows) + ";\n", encoding="utf-8")
    print(f"wrote {out} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
