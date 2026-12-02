"""EMAIL_VERIFIER=smtp: Sellbird's own check, with no paid verifier."""

import smtplib
from types import SimpleNamespace

import pytest

from sellbird.integrations import email_finder as ef
from sellbird.integrations import smtp_verifier as sv


def test_syntax():
    assert sv.valid_syntax("jane.doe@acme.com")
    assert not sv.valid_syntax("jane.doe@acme")
    assert not sv.valid_syntax("jane doe@acme.com")
    assert not sv.valid_syntax("")


def test_classify_reply():
    assert sv.classify_reply(250, "2.1.5 OK") is True
    assert sv.classify_reply(550, "5.1.1 The email account does not exist") is False
    # A refusal of the sender is not a verdict on the mailbox.
    assert sv.classify_reply(550, "5.7.1 Service unavailable, client host blocked") is None
    assert sv.classify_reply(451, "4.7.1 Greylisted, try again later") is None


def _with_server(monkeypatch, answers=None, error=None, mx="mail.acme.com"):
    async def mx_host(domain):
        return mx

    def rcpt(host, mail_from, recipients):
        if error:
            raise error
        return answers

    monkeypatch.setattr(ef, "get_mx_host", mx_host)
    monkeypatch.setattr(sv, "_rcpt", rcpt)


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,expected", [
    ([True, False], {"status": "valid", "catch_all": False}),
    ([True, True], {"status": "catch_all", "catch_all": True}),
    ([False, False], {"status": "invalid", "catch_all": False}),
    ([None, None], {"status": "unknown", "catch_all": False}),
    # Accepted, but the made-up address got no clear answer: not proven.
    ([True, None], {"status": "unknown", "catch_all": False}),
])
async def test_verdicts(monkeypatch, answers, expected):
    _with_server(monkeypatch, answers)
    assert await sv.verify_own("jane.doe@acme.com") == expected


@pytest.mark.asyncio
async def test_a_blocked_port_is_unknown_not_invalid(monkeypatch):
    for error in (TimeoutError(), ConnectionRefusedError(),
                  smtplib.SMTPServerDisconnected("closed")):
        _with_server(monkeypatch, error=error)
        assert (await sv.verify_own("jane.doe@acme.com"))["status"] == "unknown"


@pytest.mark.asyncio
async def test_no_mx_and_bad_syntax_are_invalid(monkeypatch):
    _with_server(monkeypatch, [True, False], mx=None)
    assert (await sv.verify_own("jane.doe@acme.com"))["status"] == "invalid"
    assert (await sv.verify_own("not-an-address"))["status"] == "invalid"


@pytest.mark.asyncio
async def test_disposable_domain(monkeypatch):
    _with_server(monkeypatch, [True, False])
    monkeypatch.setattr(sv, "is_disposable", lambda domain: True)
    assert (await sv.verify_own("jane.doe@acme.com"))["status"] == "disposable"


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,status", [
    ([True, False], "verified"), ([True, True], "risky"),
    ([False, False], "invalid"), ([None, None], None),
])
async def test_it_replaces_the_paid_verifiers(monkeypatch, answers, status):
    _with_server(monkeypatch, answers)

    async def paid(*args, **kwargs):
        raise AssertionError("a paid verifier was called")

    for name in ("verify_reoon", "verify_zerobounce", "verify_hunter"):
        monkeypatch.setattr(ef, name, paid)
    env = SimpleNamespace(email_verifier="smtp", smtp_verify_from="me@example.com",
                          zerobounce_api_key="key", reoon_api_key="key")
    got, catch_all = await ef._verify_candidate("jane.doe@acme.com", "google", env)
    assert got == status
    assert catch_all is (status == "risky")
