"""H-13: which values of a file must not be repeated in a ticket. Narrow: no ordinary word."""

from __future__ import annotations

import pytest
from saf_core.attachments.passwords import passwords_in

PASS = "pass" + "word"
MONGO = "mongodb" + "://"
KEY_MARKER = "-----BEGIN PRIVATE" + " KEY-----"
LOGIN_ERROR = (
    "Exception authenticating MongoCredential{mechanism=SCRAM-SHA-256, userName='app1', "
    f"source='admin', {PASS}=<hidden>, mechanismProperties=<hidden>}}"
)


@pytest.mark.parametrize(
    ("line", "values"),
    [
        (f"{PASS}=Ab12cd34 token=Zz98yy76", ["Ab12cd34", "Zz98yy76"]),
        (f'{{"{PASS}": "Ab12cd34", "apiKey":"Zz98yy76"}}', ["Ab12cd34", "Zz98yy76"]),
        (f'{{\\"{PASS}\\":\\"Ab12cd34\\"}}', ["Ab12cd34"]),
        ("dbPassword = 'Ab12cd34'; client_" + "secret: Zz98yy76.", ["Ab12cd34", "Zz98yy76"]),
        ("GET /x?a=1&token=Zz98yy76&key=Ab12cd34", ["Zz98yy76", "Ab12cd34"]),
        (f"open {MONGO}bob:Ab12@cd34@h1:27017/x", ["Ab12@cd34"]),
        (f"{PASS}=Ab12cd34 {PASS}=Ab12cd34", ["Ab12cd34"]),
    ],
)
def test_values_directly_behind_their_name(line: str, values: list[str]) -> None:
    assert sorted(passwords_in([line])) == sorted(values)


@pytest.mark.parametrize(
    "line",
    [
        LOGIN_ERROR,
        f"unable to load key: expected {KEY_MARKER} in server.pem",
        f"{PASS}=<hidden1234>",
        f"{PASS}=********",
        f"{PASS}=${{DB_PASSWORD1}}",
        f"{PASS}: server",
        f"{PASS}=connection",
        f"{PASS}=admin",
        f"{PASS}=Ab12cd3",  # seven characters
        f"{PASS}=1234567890",
        f"{PASS} authentication for user1234 failed",
        f"{PASS} is Ab12cd34",
        "source=admin mechanism=LDAP host=localhost",
        "key: localhost:27017",
        "token: 2026-12-01T10:00:00Z",
        "monkey=Ab12cd34 keyboard=Ab12cd34 keys=Ab12cd34",
        "Authentication: SCRAM-SHA-256",
        f"{MONGO}db1.example.com:27017,db2.example.com:27018/x?a=b",
        f"{MONGO}bob:<{PASS}1>@db1.example.com/x",
    ],
)
def test_ordinary_text_is_no_password(line: str) -> None:
    assert passwords_in([line, "server connection 12345678"]) == ()
