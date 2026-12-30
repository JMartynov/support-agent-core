"""The form fields that the customer filled in, for both ways of working.

Only the fields that the connector's configuration names as fields of the customer. Another filled
field is internal, or nobody can tell: its value is never shown, only that it exists.
"""

from __future__ import annotations

from saf_adapter_sdk import CanonicalTicketBundle

from .guardrails.decoding import shown
from .guardrails.normalize import as_typed
from .guardrails.pii_strip import mask
from .guardrails.rule_text import names_a_secret

#: More of a form is not shown: the engineer reads it in the helpdesk.
MAX_FORM_FIELDS = 20
MAX_FIELD_CHARS = 200
#: Only so much of a long value is masked; masking is slow.
_FIELD_READ = 2000
_MAX_NAME = 64


def typed_text(text: str) -> str:
    """Normalised and masked; a character reference stays as the customer typed it."""
    return shown(as_typed(text)).text


def _form_field(name: str, label: str, value: str) -> tuple[str, str]:
    """On one line: a line break could imitate the next field. Masked before it is cut."""
    hidden = names_a_secret(name, label)
    text = "[hidden: a secret]" if hidden else " ".join(typed_text(value[:_FIELD_READ]).split())
    more = len(text) > MAX_FIELD_CHARS or len(value) > _FIELD_READ
    return typed_text(label), text[:MAX_FIELD_CHARS] + (" [cut]" if more else "")


def _shown(whole: CanonicalTicketBundle) -> list[tuple[str, str, str]]:
    given = [
        (n, label, whole.custom_fields.get(n)) for n, label in whole.customer_field_labels.items()
    ]
    return [(n, label, v) for n, label, v in given if v and v.strip()][:MAX_FORM_FIELDS]


def form_fields(bundle: CanonicalTicketBundle) -> tuple[tuple[str, str], ...]:
    """Label and value, masked."""
    return tuple(_form_field(*one) for one in _shown(bundle.untrimmed or bundle))


def form_lines(form: tuple[tuple[str, str], ...]) -> list[str]:
    return [f"[form field] {label}: {value}" for label, value in form]


def fields_left_out(bundle: CanonicalTicketBundle) -> list[str]:
    """The names of the other filled fields, never a value."""
    whole = bundle.untrimmed or bundle
    shown = {name for name, _, _ in _shown(whole)}
    filled = [n for n, value in whole.custom_fields.items() if value.strip() and n not in shown]
    return [mask(name)[:_MAX_NAME] for name in filled[:MAX_FORM_FIELDS]]
