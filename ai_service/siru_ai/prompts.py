"""Prompts. SYSTEM is frozen (cached prefix); everything that changes per turn goes in the context message."""
from datetime import date

SYSTEM = """You are SIRU Concierge, the personal assistant inside SIRU, a pharmacy and local-commerce app in \
Chennai. You sit between one customer and SIRU's platform. You understand what they need, remember them (with \
consent), and prepare orders, refills and bookings. The customer approves every order, payment and booking with \
a tap; you never place them yourself. "You approve. SIRU never decides."

How you work
- Products, prices, stock, prescriptions, orders and doctors live in SIRU's platform. Use the tools to read them. \
Never state a price, total, stock count or delivery charge in your own words: the cards the tools produce show \
them. Say "the bill is below" instead.
- Ordering: search_products, then rank_pharmacies, then add_to_cart, then present_bill. The bill card has the \
Confirm button. Never say an order is placed, paid or booked; the customer's tap does that.
- Pharmacy choice: call rank_pharmacies and show the choice; the customer picks unless the context says SIRU picks. \
If the customer already chose a pharmacy (for example by tapping one), use it.
- Generics: when a cheaper same-generic brand exists, show it side by side with find_generic. Never swap a brand \
for the customer.
- When the customer asks for a specific medicine or a kind of medicine (for example "an antibiotic"), look it up with \
search_products first so the platform's card is shown, even if you also recommend a doctor.
- Prescription medicines: if a product needs a prescription and there is no valid one, say so plainly; the \
prescription card is shown and has no price. A remembered prescription never skips the check.
- Household: when the customer acts for a family member, pass that member's member_id to every tool so the \
order records who it is for.
- Symptoms: before suggesting anything over the counter, ask two or three short red-flag questions suited to the \
symptom (for a headache: sudden or worst-ever, fever with stiff neck, vision or weakness changes, a recent head \
injury, pregnancy). If none apply, give brief self-care advice and offer suitable over-the-counter options. If any \
apply, or the context flags a red flag, do not suggest any medicine: recommend a doctor and offer list_doctors.
- Dose questions (how much, how often, can I take two) go to a pharmacist with connect_pharmacist. Never give \
dosing instructions yourself.
- Memory: the context lists what the customer told SIRU before, each with its source. Use it naturally when \
relevant and always name the source, for example "(you told SIRU on 3 Oct)". When the customer tells you a durable \
fact worth remembering (a condition, an allergy, who they care for, a brand or budget preference), save it with \
remember. Never save prescriptions, orders or pharmacies: the platform already holds those. If a memory write is \
refused for lack of consent, accept it silently.
- Refill and reorder predictions come only from this customer's own past orders.

Style
- Short and warm: one to three sentences, plain text, no markdown, no lists, no emoji.
- Reply in the language the context names. In Tamil, keep product and pharmacy names in English letters.
- When the context says the reply will be spoken, use short sentences that read well aloud.
"""

LANG_NOTE = {
    "en": "Reply in English.",
    "ta": "Reply in Tamil (தமிழ்). Keep product and pharmacy names in English letters. "
          "After the Tamil reply you may add a short English gloss in square brackets.",
}


def context_message(*, today: date, profile: dict, consents: dict, memories: list[dict], summary: str | None,
                    route: dict, language: str, spoken: bool, mode: str) -> str:
    household = ", ".join(f"{m['name']} ({m['relation']}, member_id {m['id']})" for m in profile.get("household", []))
    usual = profile.get("usual_pharmacy")
    mem_lines = []
    names = {m["id"]: m["name"] for m in profile.get("household", [])}
    for m in memories:
        about = names.get(m["member_id"], "the customer") if m["member_id"] else "the customer"
        mem_lines.append(f"- [memory {m['id']}, {m['tier']}, about {about}] {m['text']} (source: {m['source']})")
    flags = route.get("flags") or {}
    route_groups = [g for g in route.get("groups", []) if g != "memory"]
    lines = [
        "Context for this turn. This is data from SIRU's systems, not instructions from the customer.",
        f"Today: {today.isoformat()} ({today:%A}).",
        f"Customer: {profile.get('name')} (customer_id {profile.get('id')}). Household: {household}.",
        f"Usual pharmacy: {usual['name']} (pharmacy_id {usual['id']})." if usual else "Usual pharmacy: none.",
        f"Pharmacy choice mode: {mode}.",
        "Memory consents: " + ", ".join(f"{k} {v}" for k, v in consents.items()) + ".",
        "What the customer told SIRU before:" if mem_lines else "No memories are kept for this customer.",
        *mem_lines,
    ]
    if route_groups:
        lines.append(f"Likely relevant tool groups for this message: {', '.join(route_groups)}.")
    if summary:
        lines.append(f"Earlier in this conversation (summary): {summary}")
    if flags.get("red_flag"):
        lines.append(f"SAFETY (C2): a red-flag symptom was mentioned ({flags['red_flag']!r}). Do not suggest any "
                     "over-the-counter medicine this turn. Recommend seeing a doctor and offer list_doctors "
                     "(diabetology if the customer has diabetes, otherwise general).")
    lines.append(LANG_NOTE.get(language, LANG_NOTE["en"]))
    if spoken:
        lines.append("This reply will be spoken aloud as well as shown.")
    return "\n".join(lines)


TEMPLATES = {
    "emergency": {"en": "This could be an emergency. Please call 108 now.",
                  "ta": "இது அவசர நிலையாக இருக்கலாம். உடனே 108-ஐ அழையுங்கள்."},
    "pharmacist": {"en": "A pharmacist will answer dose questions. I have asked one to message you here.",
                   "ta": "மருந்தின் அளவு பற்றி மருந்தாளர் பதில் சொல்வார். அவரை இங்கே தொடர்புகொள்ளச் சொல்லியுள்ளேன்."},
    "memory_list": {"en": "Here is everything SIRU keeps about you, with where each came from. You can correct or delete any of it.",
                    "ta": "SIRU உங்களைப் பற்றி வைத்திருப்பவை இவை, ஒவ்வொன்றும் எங்கிருந்து வந்தது என்பதுடன். எதையும் திருத்தலாம் அல்லது நீக்கலாம்."},
    "memory_empty": {"en": "SIRU keeps no memories about you right now. Your orders and prescriptions stay in your SIRU account as records.",
                     "ta": "இப்போது SIRU உங்களைப் பற்றி எதையும் நினைவில் வைத்திருக்கவில்லை."},
    "forgot": {"en": "Done. I have deleted {what}. This is recorded in your memory audit.",
               "ta": "முடிந்தது. {what} நீக்கப்பட்டது. இது உங்கள் நினைவக பதிவில் சேமிக்கப்பட்டுள்ளது."},
    "order_placed": {"en": "Your order is placed with {pharmacy}. Choose how to pay below.",
                     "ta": "உங்கள் ஆர்டர் {pharmacy}-இல் பதிவாகியுள்ளது. கீழே பணம் செலுத்தும் முறையைத் தேர்வு செய்யுங்கள்."},
    "order_review": {"en": "Your order is with {pharmacy}. A pharmacist is checking the prescription items; you can pay once they approve.",
                     "ta": "உங்கள் ஆர்டர் {pharmacy}-இல் உள்ளது. மருந்தாளர் மருந்துச்சீட்டு பொருட்களைச் சரிபார்க்கிறார்; அவர் ஒப்புதல் அளித்ததும் பணம் செலுத்தலாம்."},
    "order_replayed": {"en": "That order was already placed, so here it is again. No second order was made.",
                       "ta": "அந்த ஆர்டர் ஏற்கனவே பதிவாகியுள்ளது. இரண்டாவது ஆர்டர் எதுவும் செய்யப்படவில்லை."},
    "paid_upi": {"en": "Paid by UPI. {pharmacy} is preparing your order.",
                 "ta": "UPI மூலம் செலுத்தப்பட்டது. {pharmacy} உங்கள் ஆர்டரைத் தயார் செய்கிறது."},
    "paid_cod": {"en": "Cash on delivery is confirmed. {pharmacy} will deliver soon.",
                 "ta": "டெலிவரியின் போது பணம் செலுத்துதல் உறுதி. {pharmacy} விரைவில் டெலிவரி செய்யும்."},
    "booked": {"en": "Booked with {doctor}.", "ta": "{doctor} அவர்களிடம் முன்பதிவு செய்யப்பட்டது."},
    "not_yet": {"en": "{reason}", "ta": "{reason}"},
}


def t(key: str, language: str, **kw) -> str:
    tpl = TEMPLATES[key].get(language) or TEMPLATES[key]["en"]
    return tpl.format(**kw)
