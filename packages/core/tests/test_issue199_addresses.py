"""Issue #199: an address with letters outside A-Z is seen at every place that looks for one."""

from __future__ import annotations

from collections.abc import Callable
from unicodedata import normalize

import pytest
from hostile_text import Hostile, growth_problem
from saf_adapter_sdk.conformance_base import EMAIL_RE as CONFORMANCE
from saf_core.guardrails.email_address import EMAIL, mask_emails
from saf_core.guardrails.pii_strip import strip_pii
from saf_core.llm_router.prompt_layout import PrefixLeakError, check_static_parts
from saf_core.models import DraftReplyProposal
from saf_core.reliability.audit_trail import pii_kind
from saf_core.replies.checks import Listed, ReplyFacts, Source, text_findings
from saf_core.telemetry.otel import _safe
from saf_storage_sqlite.repositories import _EMAIL_RE as STORED

ADDRESSES = [
    "anna@example.com",
    "müller@example.com",
    normalize("NFD", "müller@example.com"),
    "jörg.weiß+x@straße.example",
    "иван@example.com",
    "info@müller.example",
    "info@пример.рф",
    "info@xn--e1afmkfd.xn--p1ai",
    "info@example.xn--p1ai",
    "अनिल@उदाहरण.भारत",
    "田中＠example.com",
    "info@例え.テスト",
]
NO_ADDRESS = [
    "mongosh@2.1.0",
    "root@localhost",
    "user@db01",
    "привет@сервер",
    "Цена 5 @ 10.50 €",
    "@Größe.Wert",
    'SELECT @имя.поле, "@typ.größe"',
    "2026-01-05 10:00:01 ERROR [größe] at com.example.Foo@1a2b3c",
    "docker pull registry.example/bild@sha256:0a1b2c",
    "npm i @scope/paket@3.0.0-rc.1",
    "mongodb+srv://cluster0.example.net/größe?w=majority",
    "Verfügbar @ Büro. Danach geht es weiter.",
]


@pytest.mark.parametrize("address", ADDRESSES)
def test_every_place_sees_the_address(address: str) -> None:
    text = f"Mail ({address}), danke"
    assert strip_pii(text).text == "Mail ([REDACTED:EMAIL]), danke"
    assert pii_kind(text) == "email"
    assert CONFORMANCE.search(text) and STORED.search(text)
    with pytest.raises(PrefixLeakError):
        check_static_parts([text])
    assert not _safe(address)


@pytest.mark.parametrize("text", NO_ADDRESS)
def test_other_text_is_no_address(text: str) -> None:
    assert strip_pii(text).text == text
    assert pii_kind(text) != "email"
    assert STORED.search(text) is None
    check_static_parts([text])


def test_a_connection_string_keeps_its_host() -> None:
    masked = strip_pii("mongodb://jörg:FAKE_pw@db1.example.net:27017/größe").text
    assert masked.endswith("[REDACTED:MONGODB_URI]@db1.example.net:27017/größe")
    assert "FAKE_pw" not in masked


HOSTILE = [
    *(
        Hostile("a@", u)
        for u in (".xn--a", "xn--", ".xn--a-", "\u00fc.", ".\u00fc", "a.", "\u00fc")
    ),
    *(
        Hostile("", u)
        for u in ("@", "\u00fc@", "\u00fc@\u00fc.", "a\uff20", "a@.xn--a", "@.\u00fc")
    ),
    Hostile("a@", ".xn--a", "田"),
]


@pytest.mark.parametrize(
    "run", [mask_emails, lambda t: sum(1 for _ in EMAIL.finditer(t)), STORED.findall]
)
def test_the_time_grows_with_the_text_only(run: Callable[[str], object]) -> None:
    assert growth_problem(run, HOSTILE) is None


def _refused(text: str, *listed: str, cited: str = "") -> bool:
    sources = [Source("kb1", cited)] if cited else []
    draft = DraftReplyProposal(text=text)
    found = text_findings(draft, ReplyFacts("", "", ()), sources, Listed(domains=listed))
    return "unlisted_address" in found.problems


@pytest.mark.parametrize(
    "domain", ["müller-shop.de", "straße.de", "ß.de", "shop.müller.de", "smørrebrød.dk", "łódź.pl"]
)
def test_a_web_address_with_other_letters_must_be_listed(domain: str) -> None:
    text = f"Mehr steht auf {domain}."
    assert _refused(text) and _refused(normalize("NFD", text))
    assert not _refused(text, domain) and not _refused(normalize("NFD", text), domain)
    assert not _refused(text, cited=f"Siehe {domain}.")


def test_an_accent_does_not_make_a_listed_web_address() -> None:
    for text in ("See exämple.com.", "See shop.examplé.com."):
        assert _refused(text, "example.com") and _refused(text, cited="See example.com.")
    assert _refused("Siehe muller.de.", "müller.de")
    assert _refused("Siehe müller.de.a.b.c.d.e.f.com.", "müller.de")
    assert not _refused("See docs.example.com.", "example.com")


@pytest.mark.parametrize(
    "text", ["Die Datei größe.txt fehlt.", "Öffnen Sie menü.öffnen.", "Z.B. über.uns"]
)
def test_a_file_name_is_no_web_address(text: str) -> None:
    assert not _refused(text)
