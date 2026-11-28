"""Pre-router (rules, no model) and output guard behaviour."""
import pytest

from siru_ai.db import open_pool
from siru_ai.guardrails import OutputGuard, SentenceBuffer, load_policy
from siru_ai.router import pre_route


@pytest.fixture(scope="session")
async def policy():
    await open_pool()
    return await load_policy(force=True)


@pytest.mark.parametrize("text", ["chest pain, can't breathe", "நெஞ்சு வலி, மூச்சு விட முடியவில்லை",
                                  "My dad is unconscious"])
async def test_emergency_routes_by_rules(policy, text):
    r = pre_route("text", text, policy)
    assert r.name == "emergency" and r.by == "rules"


async def test_emergency_beats_everything(policy):
    assert pre_route("text", "how many tablets for chest pain", policy).name == "emergency"


@pytest.mark.parametrize("text,route", [
    ("What do you remember about me?", "memory.list"),
    ("please delete my preferences", "memory.forget_preference"),
    ("forget everything", "memory.forget_all"),
    ("how many tablets should my mother take?", "pharmacist"),
    ("எத்தனை மாத்திரை சாப்பிட வேண்டும்?", "pharmacist"),
])
async def test_rule_routes(policy, text, route):
    assert pre_route("text", text, policy).name == route


async def test_red_flag_sets_no_otc_and_booking(policy):
    r = pre_route("text", "my feet feel numb", policy)
    assert r.name == "agent" and r.flags["red_flag"] and "booking" in r.groups


async def test_tamil_order_goes_to_care_and_commerce(policy):
    r = pre_route("text", "சுகர் மாத்திரை தீர்ந்துவிட்டது", policy)
    assert {"care", "commerce"} <= set(r.groups)


async def test_unclear_text_goes_to_classifier(policy):
    assert pre_route("text", "hmm okay", policy).by == "classifier"


def test_sentence_buffer_streams_sentences():
    sb = SentenceBuffer()
    out = sb.feed("Dr. Ravi is a diabetologist. He has slots")
    assert out == ["Dr. Ravi is a diabetologist."]
    out += sb.feed(" today.\nShall I show them?")
    assert out[-1] == "He has slots today."
    assert sb.flush() == ["Shall I show them?"]


async def test_c7_blocks_invented_price_allows_platform_price(policy):
    g = OutputGuard(policy)
    g.observe_tool("present_bill", {"total_paise": 7100, "lines": [{"unit_price_paise": 3000}]})
    assert g.check_sentence("Your total is ₹71.") == "Your total is ₹71."
    out = g.check_sentence("Dolo is just ₹25 today.")
    assert "₹25" not in out and g.events[-1]["check"] == "C7"


async def test_c4_blocks_dosing(policy):
    g = OutputGuard(policy)
    out = g.check_sentence("Take one tablet every 6 hours.")
    assert "every 6 hours" not in out and g.events[-1]["check"] == "C4"


async def test_c3_no_price_next_to_gated_product(policy):
    g = OutputGuard(policy)
    g.observe_tool("search_products", {"results": [{"name": "Mox 500", "price_hidden": True}], "x_paise": 9000})
    out = g.check_sentence("Mox 500 is ₹90 at Avadi Care.")
    assert "₹90" not in out and g.events[-1]["check"] == "C3"


async def test_c8_adds_missing_source(policy):
    g = OutputGuard(policy, memories=[{"id": 2, "text": "Allergic to amoxicillin", "relation": {"allergic_to": "amoxicillin"},
                                       "source": "told SIRU in chat, 3 Oct"}])
    out = g.check_sentence("Saroja is allergic to amoxicillin.")
    assert "told SIRU in chat, 3 Oct" in out
    out2 = g.check_sentence("Saroja is allergic to amoxicillin, as you told SIRU on 3 Oct.")
    assert out2.count("3 Oct") == 1


async def test_c10_flag_added_if_model_omits_it(policy):
    g = OutputGuard(policy)
    g.observe_tool("save_prescription_for_review", {"allergy_flags": [
        {"allergen": "amoxicillin", "text": "Saroja is allergic to amoxicillin (told SIRU in chat, 3 Oct)"}]})
    g.check_sentence("I have saved the prescription for a pharmacist.")
    closing = g.closing_sentences()
    assert closing and "amoxicillin" in closing[0]
