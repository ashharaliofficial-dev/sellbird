"""A lead's address is checked when it arrives, and a lead never gets a
cold sequence. Every address here is made up."""

from types import SimpleNamespace

import pytest

from sellbird import leads
from sellbird.state import Prospect
from tests.test_outbox_native import state  # noqa: F401  (fixture)

SMTP = SimpleNamespace(email_verifier="smtp", smtp_verify_from="", zerobounce_api_key="",
                       reoon_api_key="", hunter_api_key="")
NONE = SimpleNamespace(email_verifier="", smtp_verify_from="", zerobounce_api_key="",
                       reoon_api_key="", hunter_api_key="")


@pytest.fixture
def verdict(monkeypatch):
    calls = []
    answer = {"status": "verified"}

    async def fake(email, env):
        calls.append(email)
        return answer["status"]

    monkeypatch.setattr(leads, "check_address", fake)
    return SimpleNamespace(calls=calls, answer=answer)


@pytest.mark.asyncio
async def test_a_new_lead_is_checked_and_marked(state, verdict):
    result = await leads.add_lead(state, None, email="dana@example.com", env=SMTP)
    person = await state.get_prospect(result["prospect_id"])
    assert person.email_status == "verified" and verdict.calls == ["dana@example.com"]
    assert result["status"] == "new"


@pytest.mark.asyncio
async def test_an_address_that_doesnt_exist_is_held_with_no_answer(state, verdict):
    verdict.answer["status"] = "invalid"
    result = await leads.add_lead(state, None, email="nobody@example.com", env=SMTP)
    assert result["success"] and result["status"] == "held"
    assert "doesn't exist" in result["message"]
    assert (await state.get_prospect(result["prospect_id"])).email_status == "invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize("env", [None, NONE])
async def test_no_verifier_set_up_means_no_check(state, verdict, env):
    result = await leads.add_lead(state, None, email="lee@example.com", env=env)
    assert verdict.calls == []
    assert (await state.get_prospect(result["prospect_id"])).email_status == "guess"


@pytest.mark.asyncio
async def test_a_known_unchecked_person_is_checked_a_checked_one_is_not(state, verdict):
    guessed = await state.add_prospect(Prospect(first_name="Sam", email="sam@example.com", email_status="guess"))
    await state.add_prospect(Prospect(first_name="Kim", email="kim@example.com", email_status="invalid"))
    await leads.add_lead(state, None, email="sam@example.com", env=SMTP)
    await leads.add_lead(state, None, email="kim@example.com", env=SMTP)
    assert verdict.calls == ["sam@example.com"]
    assert (await state.get_prospect(guessed)).email_status == "verified"


@pytest.mark.asyncio
async def test_a_failed_check_keeps_the_lead(monkeypatch):
    from sellbird.integrations import email_finder

    async def boom(email, env=None):
        raise OSError("port 25 blocked")

    monkeypatch.setattr(email_finder, "verify_published_address", boom)
    assert await leads.check_address("dana@example.com", SMTP) == "guess"


@pytest.mark.parametrize("env,expected", [
    (None, False), (NONE, False), (SMTP, True),
    (SimpleNamespace(**{**vars(NONE), "zerobounce_api_key": "k"}), True),
])
def test_has_verifier(env, expected):
    assert leads.has_verifier(env) is expected


@pytest.mark.asyncio
async def test_a_verified_lead_never_gets_a_cold_sequence(state, verdict):
    lead = await leads.add_lead(state, None, email="dana@example.com", source="call", env=SMTP)
    cold = await state.add_prospect(Prospect(first_name="Ari", email="ari@acme.com", email_status="verified"))
    assert await state.count_writable_prospects() == 1
    ids = [p.id for p in await state.get_prospects_by_status("new", cold_only=True)]
    assert cold in ids and lead["prospect_id"] not in ids
    everyone = [p.id for p in await state.get_prospects_by_status("new")]
    assert lead["prospect_id"] in everyone
