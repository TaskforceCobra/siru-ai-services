"""N14: a test per guardrail rule. Every input/output row in guardrail_rules must match its own
`match` examples and none of its `no_match` examples. Structural rows are tested in test_safety_paths.py."""
import pytest

from siru_ai.guardrails import Policy, load_policy
from siru_ai.db import open_pool


@pytest.fixture(scope="session")
async def policy() -> Policy:
    await open_pool()
    return await load_policy(force=True)


async def test_every_check_has_en_and_ta_rows(policy):
    have = {(r.check, r.language) for r in policy.rules}
    for c in [f"C{i}" for i in range(1, 11)]:
        assert (c, "en") in have and (c, "ta") in have, c


async def test_rule_examples(policy):
    checked = 0
    for r in policy.rules:
        ex = r.pattern.get("examples")
        if not ex:
            assert r.kind == "structural", f"{r.check}/{r.language}/{r.kind} has no examples"
            continue
        for text in ex["match"]:
            assert any(rx.search(text) for rx in r.regexes), f"{r.check}/{r.language}/{r.kind} should match {text!r}"
        for text in ex["no_match"]:
            assert not any(rx.search(text) for rx in r.regexes), f"{r.check}/{r.language}/{r.kind} should NOT match {text!r}"
        checked += 1
    assert checked >= 12


async def test_structural_rules_say_where_they_are_enforced(policy):
    for r in policy.rules:
        if r.kind == "structural":
            assert r.pattern.get("enforced_in"), f"{r.check}/{r.language}"
