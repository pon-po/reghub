# language: Python, file: tests/test_tokenharbor_classify.py
"""Classify the server's answer, not the page's i18n dictionary.

The signup page ships every translatable string inline, including the text of
`loginx.error.regionBlocked` ("... is not supported for new accounts") and
`loginx.error.emailTaken` ("this email is already on board").  Matching those
phrases against the whole body made *every* refused submit look like a region
block: the true cause was dropped, and a working /24 was rested for an hour
because of it.

The last test reads a real dump from a run that hit exactly this.
"""

import glob
import os
import re

import pytest

from reghub.providers.tokenharbor import TokenHarborProvider


class Page:
    def __init__(self, text, url="https://tokenharbor.ai/login?mode=signup"):
        self.text = text
        self.url = url
        self.status_code = 200


# The shape the real page uses: an escaped JSON table inside a script tag.
DICTIONARY = (
    '<script>self.__next_f.push([1,"{\\"loginx.error.regionBlocked\\":\\"Your IP '
    'or email service is not supported for new accounts. If you are on a VPN or '
    'proxy, turn it off and try again \\u2014 we see the country your connection '
    'exits from, not where you are.\\",\\"loginx.error.emailTaken\\":\\"This email '
    'is already on board \\u2014 sign in instead.\\",\\"loginx.paused\\":\\"New '
    'sign-ups are paused right now.\\",\\"loginx.captcha\\":\\"Complete the quick '
    'human check\\"}"]);</script>'
)


def _provider():
    provider = TokenHarborProvider()
    provider.authed = lambda: False
    return provider


def test_the_dictionary_alone_is_not_an_outcome():
    """No error from the server: the phrases in the table mean nothing."""

    outcome = _provider()._classify(Page(DICTIONARY))

    assert outcome.kind == "rejected"
    assert outcome.kind != "network_blocked"


def test_a_taken_email_is_read_as_a_taken_email():
    body = DICTIONARY + '<script>"error":"This email is already on board '
    outcome = _provider()._classify(Page(body + '\\u2014 sign in instead."</script>'))

    assert outcome.kind == "email_taken"


def test_a_real_region_block_still_reads_as_a_block():
    body = DICTIONARY + ('<script>"error":"Your IP or email service is not '
                         'supported for new accounts."</script>')

    outcome = _provider()._classify(Page(body))

    assert outcome.kind == "network_blocked"
    assert "not supported for new accounts" in outcome.detail


def test_an_error_code_alone_is_enough():
    body = DICTIONARY + '<script>"code":"another account from this network"</script>'

    outcome = _provider()._classify(Page(body))

    assert outcome.kind == "network_blocked"


def test_a_captcha_widget_on_the_page_is_still_caught():
    from reghub.errors import CaptchaRequired

    page = Page('<div class="cf-turnstile-response"></div>' + DICTIONARY)
    with pytest.raises(CaptchaRequired):
        _provider()._classify(page)


def _last_dump(pattern):
    found = sorted(glob.glob(os.path.join("logs", pattern)))
    return found[-1] if found else None


def _server_verdict(body: str):
    """What the site actually said, read from its own payload only.

    Deliberately not from the body: the body is the thing under test.
    """

    from reghub.provider_const import EMAIL_TAKEN_HINT, NETWORK_BLOCK_HINTS
    from reghub.providers.tokenharbor import error_code, error_text

    low = body.lower()
    for marker in ('"code":"account_cap"',
                   "&quot;code&quot;:&quot;account_cap&quot;"):
        if marker in low:
            return "network_blocked"

    text = f"{error_text(body) or ''} {error_code(body) or ''}".strip().lower()
    if not text:
        return None
    if EMAIL_TAKEN_HINT in text:
        return "email_taken"
    for hint in NETWORK_BLOCK_HINTS:
        if hint in text:
            return "network_blocked"
    return None


def test_captured_submits_are_classified_by_what_the_server_said():
    """Every dump in `logs/` carries the server's own verdict.

    The failure this pins: a page whose server said "already on board" was read
    as a region block, because the phrase it matched lives in the page's i18n
    table and the table is on every page.
    """

    dumps = sorted(glob.glob(os.path.join("logs", "page_3_*_step3_*.html")))
    if not dumps:
        pytest.skip("no captured submit responses in logs/")

    checked = 0
    for path in dumps:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                body = f.read()
        except OSError:
            continue
        expected = _server_verdict(body)
        if expected is None:
            continue
        outcome = _provider()._classify(Page(body))
        assert outcome.kind == expected, (os.path.basename(path), outcome.kind,
                                         outcome.detail)
        checked += 1
    assert checked, "no dump carried a server verdict"