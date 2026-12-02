"""Verify an address yourself, with no paid verifier.

Turned on with ``EMAIL_VERIFIER=smtp`` in .env. Four checks, in order:
syntax, the domain's MX record, a disposable-domain list, then an SMTP
conversation with the domain's mail server that stops after RCPT TO, so no
email is ever sent.

The answer is a verdict dict in the shape the paid verifiers return
(``{"status": ..., "catch_all": bool}``), so ``_status_from_verdict`` grades
it like any other:

* ``valid``      the server accepted the address and refused a made-up one
* ``catch_all``  the server accepts every address, so acceptance proves nothing
* ``invalid``    bad syntax, no MX record, or the server said no such mailbox
* ``disposable`` a throwaway-address domain
* ``unknown``    couldn't tell: port 25 blocked, a timeout, greylisting, or the
                 server refusing *us* (a blocklisted IP) and not the address

``unknown`` matters. A refusal is only read as "no such mailbox" when the
server says so; anything else stays a guess, so a blocked port or a bad IP
reputation never marks real people invalid.

It needs outbound port 25, which most cloud hosts and some ISPs block, and
some large providers drop the connection before answering. Probing many
addresses from one IP can also get that IP blocklisted.
"""

import asyncio
import logging
import random
import re
import smtplib
from typing import Optional

logger = logging.getLogger("sellbird.smtp_verifier")

SYNTAX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+$")
SMTP_TIMEOUT = 15
DEFAULT_MAIL_FROM = "verify@example.com"

# Words a server uses when it refuses the sender (policy, reputation), as
# opposed to the mailbox. A 5.7.x enhanced code means the same.
_REFUSED_US = ("5.7.", "blocked", "blocklist", "blacklist", "spamhaus", "policy",
               "reputation", "denied", "not allowed", "rejected due", "banned",
               "rate limit", "too many")
_NO_MAILBOX_CODES = (550, 551, 553)


def valid_syntax(email: str) -> bool:
    return bool(SYNTAX.match(email or ""))


def is_disposable(domain: str) -> bool:
    """True for a throwaway-address domain. Needs the optional
    ``disposable-email-domains`` package; without it nothing is disposable."""
    try:
        from disposable_email_domains import blocklist
    except ImportError:
        return False
    return domain.lower() in blocklist


def classify_reply(code: int, message: str) -> Optional[bool]:
    """One RCPT reply -> True (accepted), False (no such mailbox), None (can't tell)."""
    if code in (250, 251):
        return True
    text = (message or "").lower()
    if code in _NO_MAILBOX_CODES and not any(word in text for word in _REFUSED_US):
        return False
    return None


def _rcpt(mx_host: str, mail_from: str, recipients: list[str]) -> list[Optional[bool]]:
    """One SMTP conversation asking about each recipient. Blocking."""
    answers: list[Optional[bool]] = []
    server = smtplib.SMTP(timeout=SMTP_TIMEOUT)
    try:
        server.connect(mx_host, 25)
        server.ehlo()
        code, _ = server.mail(mail_from)
        if code != 250:
            return [None] * len(recipients)
        for recipient in recipients:
            code, message = server.rcpt(recipient)
            answers.append(classify_reply(code, message.decode(errors="replace")))
    finally:
        try:
            server.quit()
        except Exception:
            pass
    return answers


async def verify_own(email: str, mail_from: str = "") -> Optional[dict]:
    """Grade one address with the four checks above."""
    from sellbird.integrations.email_finder import get_mx_host

    email = (email or "").strip().lower()
    if not valid_syntax(email):
        return {"status": "invalid", "catch_all": False}
    local, domain = email.rsplit("@", 1)
    mx_host = await get_mx_host(domain)
    if not mx_host:
        return {"status": "invalid", "catch_all": False}
    if is_disposable(domain):
        return {"status": "disposable", "catch_all": False}

    # A made-up address in the same conversation: a server that accepts it
    # accepts everything, and its "yes" to the real one means nothing.
    fake = f"zz-no-such-user-{random.randint(10**7, 10**8)}@{domain}"
    try:
        loop = asyncio.get_running_loop()
        real, made_up = await loop.run_in_executor(
            None, _rcpt, mx_host, mail_from or DEFAULT_MAIL_FROM, [email, fake])
    except (OSError, smtplib.SMTPException, ValueError) as e:
        logger.debug(f"SMTP check couldn't finish for {domain}: {type(e).__name__}")
        return {"status": "unknown", "catch_all": False}

    if real is False:
        return {"status": "invalid", "catch_all": False}
    if real is True and made_up is True:
        return {"status": "catch_all", "catch_all": True}
    if real is True and made_up is False:
        return {"status": "valid", "catch_all": False}
    return {"status": "unknown", "catch_all": False}
