"""Issue #76: IBANs, national phone formats and a card with its expiry date.

Only published example numbers: the IBAN examples of the registry, test card numbers of payment
providers, and phone numbers of ranges reserved for fiction or with the digits 1234567.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable

import pytest
from saf_core.guardrails.pii_strip import _CARD_AND_EXPIRY, strip_pii

CARD, IBAN, PHONE = "[REDACTED:CARD]", "[REDACTED:IBAN]", "[REDACTED:PHONE]"


def _masked(text: str) -> str:
    return strip_pii(text).text


@pytest.mark.parametrize("line_break", ["\n", "\r\n", " \n", "\n> "])
@pytest.mark.parametrize("cut", [4, 9, 11, 14, 18])
@pytest.mark.parametrize("written", ["DE89 3704 0044 0532 0130 00", "GB82 WEST 1234 5698 7654 32"])
def test_an_iban_over_two_lines_is_masked(written: str, cut: int, line_break: str) -> None:
    parts = (written[:cut].rstrip(), written[cut:].lstrip())
    shown = line_break.replace(" ", "").replace(">", "")
    assert _masked(f"Pay to {line_break.join(parts)} please") == f"Pay to {IBAN}{shown} please"


@pytest.mark.parametrize(
    "written",
    [
        "DE89 3704 0044 0532 0130 00",
        "DE89370400440532013000",
        "de89370400440532013000",
        "DE89\u00a03704\u00a00044\u00a00532\u00a00130\u00a000",
        "DE89 370 400 44 0532013000",
        "GB82 WEST 1234 5698 7654 32",
        "NO93 8601 1117 947",
        "BE68 5390 0754 7034",
        "FR14 2004 1010 0505 0001 3M02 606",
        "MT84 MALT 0110 0001 2345 MTLC AST0 01S",
    ],
)
def test_an_iban_is_masked(written: str) -> None:
    found = strip_pii(f"IBAN: {written}, or ({written}) BIC 77")
    assert found.text == f"IBAN: {IBAN}, or ({IBAN}) BIC 77"
    assert found.kinds == ("IBAN",)


@pytest.mark.parametrize(
    "text",
    [
        "DE88 3704 0044 0532 0130 00",  # wrong check digits
        "DE89 3704 0044 0532 0130",  # too short
        "DE893704004405320130001",  # too long
        "XDE89370400440532013000",
        "DE89370400440532013000-A7",
        "ZZ89370400440532013000",  # no such country
        "DE8 93704 00440 53201 3000",
        "DE89\n3704 0044\n0532 0130 00",  # over three lines
        "GB82 WE ST12 345 698 7654 32",  # letters in no usual groups
        "AB12-CD34-EF56-GH78-IJ90",
    ],
)
def test_other_ids_are_no_iban(text: str) -> None:
    assert IBAN not in _masked(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tel: 0170 1234567", "Tel: #"),
        ("Call me on 0170/1234567.", "Call me on #."),
        ("My phone number is 0049 170 1234567", "My phone number is #"),
        ("My number is 0170-1234567", "My number is #"),
        ("mobile 01701234567", "mobile #"),
        ("Phone 0049-170-1234567 or 0171 1234567", "Phone # or #"),
        ("Phone:\n0170 1234567\n0171 1234567", "Phone:\n#\n#"),
        ("0170 1234567 (mobile)", "# (mobile)"),
        ("Please call 020 7946 0958, thanks", "Please call #, thanks"),
        ("reach me at 00442079460958", "reach me at #"),
        ("Cell: 0170 123 45 67", "Cell: #"),
        ("Anna\nT: 030 1234567 | M: 0170 1234567", "Anna\nT: # | M: #"),
        ("Handy: (0170) 1234567", "Handy: #"),
        # German
        ("Telefonnummer: 0170 1234567", "Telefonnummer: #"),
        ("Meine Mobilnummer ist 0170 1234567", "Meine Mobilnummer ist #"),
        ("Handynummer 0170 1234567", "Handynummer #"),
        ("Mobilfunknummer 0170 1234567", "Mobilfunknummer #"),
        ("Telefonnr. 030 1234567", "Telefonnr. #"),
        ("Tel.-Nr.: 030 1234567", "Tel.-Nr.: #"),
        ("Handynr.: 0170 1234567", "Handynr.: #"),
        ("Rufnr. 030 1234567", "Rufnr. #"),
        ("Sie erreichen mich unter 0170 1234567", "Sie erreichen mich unter #"),
        ("Sie erreichen uns ab 9 Uhr unter 0170 1234567", "Sie erreichen uns ab 9 Uhr unter #"),
        ("Ich bin erreichbar unter: 0170 1234567", "Ich bin erreichbar unter: #"),
        ("Rufen Sie mich unter 0170 1234567 an.", "Rufen Sie mich unter # an."),
        ("Bitte unter der Nummer 0170 1234567 an", "Bitte unter der Nummer # an"),
        ("Unter 0170 1234567 bin ich gern erreichbar", "Unter # bin ich gern erreichbar"),
        (
            "Sie k\u00f6nnen mich unter 0170 1234567 erreichen",
            "Sie k\u00f6nnen mich unter # erreichen",
        ),
        ("Ruf mich bitte an: 0170 1234567", "Ruf mich bitte an: #"),
        ("Festnetz 030 1234567, Durchwahl 030 1234568", "Festnetz #, Durchwahl #"),
        ("Meine Handynummer lautet 0170 1234567", "Meine Handynummer lautet #"),
        # French
        ("Je suis joignable au 01 99 00 12 34", "Je suis joignable au #"),
        ("Vous pouvez m'appeler au 01 99 00 12 34", "Vous pouvez m'appeler au #"),
        ("Mon portable est le 06 39 98 12 34", "Mon portable est le #"),
        ("T\u00e9l. portable : 06 39 98 12 34", "T\u00e9l. portable : #"),
        ("T\u00e9l : 01 99 00 12 34", "T\u00e9l : #"),
        ("t\u00e9l. 01.99.00.12.34", "t\u00e9l. #"),
        ("Port. : 06 39 98 12 34", "Port. : #"),
        ("port. 0033 6 39 98 12 34", "port. #"),
        ("Appelez-moi au 06 39 98 12 34", "Appelez-moi au #"),
        ("appelez le 01 99 00 12 34", "appelez le #"),
        # English, and a word between two numbers
        ("Contact number: 020 7946 0958", "Contact number: #"),
        ("contact phone no. 020 7946 0958", "contact phone no. #"),
        ("Tel 0170 1234567 or also 0171 1234567", "Tel # or also #"),
        ("Tel 0170 1234567, alternatively 0171 1234567", "Tel #, alternatively #"),
        ("Tel 0170 1234567 oder auch 0171 1234567", "Tel # oder auch #"),
        ("Tel 0170 1234567 bzw. 0171 1234567", "Tel # bzw. #"),
        ("T\u00e9l 01 99 00 12 34 ou 06 39 98 12 34", "T\u00e9l # ou #"),
        ("Tel 0170 1234567 has 0171 1234567 rows", "Tel # has 0171 1234567 rows"),
        ("Tel. 030 1234567\n/ 0170 1234567", "Tel. #\n/ #"),
        ("Tel. 030 1234567\n| 0170 1234567", "Tel. #\n| #"),
        ("Tel. 030 1234567\n, or 0170 1234567", "Tel. #\n, or #"),
        ("Tel. 030 1234567 |\n0170 1234567", "Tel. # |\n#"),
        ("R\u00fcckruf bitte unter 0170 1234567", "R\u00fcckruf bitte unter #"),
        ("Mob. 0170 1234567", "Mob. #"),
        ("Ph: 020 7946 0958", "Ph: #"),
        ("My cell is 0170 1234567", "My cell is #"),
        ("Cell. 0170 1234567", "Cell. #"),
        ("Callback number 020 7946 0958", "Callback number #"),
        ("Portable : 06 39 98 12 34", "Portable : #"),
        ("Mon num\u00e9ro est le 06 39 98 12 34", "Mon num\u00e9ro est le #"),
        ("Vous pouvez me joindre au 01 99 00 12 34", "Vous pouvez me joindre au #"),
        # clear without a cue word
        ("Regards\n0049 170 1234567", "Regards\n#"),
        ("0049 (0)170 1234567", "#"),
        ("Office (0170) 1234567", "Office #"),
        ("Office (020) 7946 0958", "Office #"),
    ],
)
def test_a_national_phone_number_is_masked(text: str, expected: str) -> None:
    assert _masked(text) == expected.replace("#", PHONE)


@pytest.mark.parametrize(
    "text",
    [
        "The phone app shows error 0170 1234567",
        "0170 1234567 rows",
        "0170 1234567 phone records",
        "ticket number 0170 1234567",
        "cell 0170 1234567 is empty",
        "api call 0170 1234567 failed",
        "job 0049 170 1234567 bytes",
        "0049 170 1234567\n0050 171 1234568\n0051 172 1234569",
        "Call me on 05.01.2027 10:00",
        "Call me on 05 01 2027 at 10",
        "Phone gateway: 010.000.000.001",
        "Call me on 05.01.2027 1000",
        "phone: 010.100.100.101",
        "4711 (0170) 1234567 rows",
        "call 0123 4567",
        "phone: 0170.1234567.x/2",
        "2026-01-31 08:15:30 0170 1234567",
        "(0170) 1234567 (0171) 1234567 12",
        "from 0800 to 1700, port 01521, size 0001048576",
        "Port 0612345678 is closed",
        "It uses that port. 0170 1234567 rows were read",
        "unter 0170 1234567 anlegen",
        "Der Eintrag liegt unter 0170 1234567 an Position 3",
        "Seriennummer 0170 1234567",
        "Portable version 0170 1234567",
        "Portable 0170 1234567 installed",
        "callback 0170 1234567 failed",
        "mob 0170 1234567 spawned",
        "phase ph 0170 1234567",
        "num\u00e9ro 0170 1234567",
        "unter 0170 1234567 ist der Eintrag nicht mehr da",
        "contact 0170 1234567 has no address",
        "Vorgangsnr. 0170 1234567",
        "or also 0170 1234567",
        "Llame al 612 345 678",  # Spanish numbers have no zero in front: not found, documented
    ],
)
def test_other_numbers_with_a_zero_stay(text: str) -> None:
    assert _masked(text) == text


@pytest.mark.parametrize("expiry", ["12/27", "12/2027", "12-27", "12/27 123", "exp 12/27"])
@pytest.mark.parametrize("separator", [" ", ", ", "; ", " | ", "/"])
@pytest.mark.parametrize(
    "card",
    ["4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111", "3782 822463 10005"],
)
def test_a_card_before_its_expiry_date_is_masked(card: str, separator: str, expiry: str) -> None:
    text = f"Card {card}{separator}{expiry} please"
    expected = expiry.replace("123", "[REDACTED:CARD_CODE]")  # issue #161
    assert _masked(text) == f"Card {CARD}{separator}{expected} please"


def test_a_split_card_before_its_expiry_date_is_masked() -> None:
    assert _masked("4111 1111\n1111 1111 12/27") == f"{CARD}\n 12/27"


@pytest.mark.parametrize("rest", ["12", "123", "13/27", "12/27/2026", "12/271"])
def test_a_card_is_read_apart_from_other_digits_behind_it(rest: str) -> None:
    """Until issue #161 only an expiry date was, and a card with its security number was shown."""
    assert _masked(f"4111 1111 1111 1111 {rest}").startswith(CARD)
    assert _masked(f"4111 1111 1111 1112 12/27 {rest}").startswith("4111")


_RANDOM = random.Random(76)  # noqa: S311 - test data, always the same
_HEX = "0123456789abcdef"
_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _some(signs: str, size: int) -> str:
    return "".join(_RANDOM.choices(signs, k=size))


def _number(low: int, high: int) -> int:
    return _RANDOM.randint(low, high)


def _time() -> str:
    return f"2026-{_number(1, 12):02}-{_number(1, 28):02} {_number(0, 23):02}:{_number(0, 59):02}"


ROWS: dict[str, Callable[[], str]] = {
    "hash": lambda: _some(_HEX, _RANDOM.choice([16, 20, 24, 32, 40, 64])),
    "uuid": lambda: str(uuid.UUID(int=_RANDOM.getrandbits(128))),
    "licence key": lambda: "-".join(_some(_BASE36, 4) for _ in range(5)),
    "licence key in groups": lambda: " ".join(_some(_BASE36, 4) for _ in range(6)),
    "id with a country code": lambda: f"DE{_some(_BASE36, 20)}",
    "ticket": lambda: f"ticket {_number(0, 10**10):010} phone app, call {_number(0, 999)}",
    "log": lambda: (
        f"{_time()} {_number(0, 9999):04} size {_number(0, 10**7)}, port 0{_number(80, 9999)}"
    ),
    "padded columns": lambda: f"{_number(0, 9999):04} {_number(0, 999)} {_number(0, 10**8)}",
    "padded ids": lambda: f"{_number(0, 10**11):012}",
    "slashes": lambda: f"{_number(0, 999):04}/{_number(0, 10**7):07}",
    "groups of four": lambda: (
        " ".join(str(_number(1000, 9999)) for _ in range(4)) + f" {_number(10, 99)}"
    ),
    "epoch": lambda: f"{_number(1_700_000_000, 1_800_000_000)} 0{_number(1000, 9999)}",
}


#: The check digits let 1 of 97 fitting ids through.
LIMITS = {"id with a country code": 10}


@pytest.mark.parametrize("name", ROWS)
def test_random_tables_and_logs_stay(name: str) -> None:
    """Of 2000 texts with three rows each."""
    _RANDOM.seed(76)
    changed = 0
    for _ in range(2000):
        text = "\n".join(ROWS[name]() for _ in range(3))
        kinds = _new_kinds(text)
        changed += bool(kinds)
    assert changed <= LIMITS.get(name, 2)


def _new_kinds(text: str) -> set[str]:
    """What the rules of this issue find; the older card rule has its own limits."""
    kinds = {"IBAN", "PHONE"} & set(strip_pii(text).kinds)
    return kinds | ({"CARD"} if _CARD_AND_EXPIRY.search(text) else set())


def test_masking_twice_changes_nothing() -> None:
    _RANDOM.seed(76)
    parts = (
        *("DE89 3704 0044 0532 0130 00", "DE89 3704 0044\n0532 0130 00", "GB82WEST12345698765432"),
        *("Tel 0170 1234567", "0171 1234567", "0049 170 1234567", "(020) 7946 0958"),
        *("4111 1111 1111 1111 12/27", "4111 1111\n1111 1111 12/27", "+44 20 7946 0958"),
        *("phone", "or", "12", "rows", "192.0.2.1", "2026-01-31", "4711", "0815"),
    )
    for _ in range(3000):
        text = _RANDOM.choice([" ", "\n", ", "]).join(_RANDOM.choices(parts, k=8))
        once = _masked(text)
        assert _masked(once) == once, text
