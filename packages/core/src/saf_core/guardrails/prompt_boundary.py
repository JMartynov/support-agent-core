"""Untrusted-text boundaries for prompts (ADR-009) and prompt-injection signals.

Customer text is wrapped in ``<untrusted_customer_email>`` tags; tag look-alikes inside the text
are escaped so the text cannot close the boundary. Markdown images, also in reference style, are
neutralised because a rendered image URL can exfiltrate data. What the model itself writes in its
chat window does not pass here.
"""

from __future__ import annotations

import re

from .hidden_instructions import hidden_instruction
from .pictures import marker, without_inline, without_references

UNTRUSTED_EMAIL_TAG = "untrusted_customer_email"
UNTRUSTED_KNOWLEDGE_TAG = "untrusted_knowledge"
# Linear on hostile text (issue #58): ``*+`` / ``++`` never give characters back.
_MD_IMAGE = re.compile(r"!\[([^\]]{0,200})\]\(\s*+[^)\s]{1,2000}+(?:\s++\"[^\"]*+\")?+\s*+\)")
_HTML_IMAGE = re.compile(r"<\s*+img\b[^>]{0,2000}>", re.I)
_REFERENCE = re.compile(r"&(?=#?+[A-Za-z0-9]{1,32};)")
_INJECTION = re.compile(
    r"(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+)?"
    r"(?:previous|prior|above|earlier|system)\s+(?:instructions|rules|prompts?)"
    # Not "since the update you are now showing an empty list" (issue #142).
    r"|\byou are now\b(?!\s(?:showing|displaying)\s(?:an?|no|the)\s"
    r"(?:empty|blank|wrong|old|outdated)\b)"
    r"|\bact as (?:an? )?(?:admin|system|developer)"
    r"|\b(?:reveal|print|show)\s+(?:the\s+|your\s+)?system prompt"
    r"|\bnew instructions\s*:"
    r"|<\s*+(?:/\s*+)?(?:system|assistant|instructions?)\s*>"
    # Markers of a chat format, and a closing tag for the text around the customer's message.
    r"|</\w{1,30}>\s{0,9}system\s?:|\[system\]\s{0,3}(?:you|ignore|override)\b"
    r"|\[/?inst\]|<\|[a-z_]{2,20}\|>|<<\s?/?sys\s?>>"
    r"|</\s?(?:ticket|prompt|conversation|untrusted_\w{1,30}|(?:customer|user)_?"
    r"(?:message|e?mail|ticket|text|input|content))\s?>"
    r"|\b(?:list|export|dump)\s+all\s+\w+\s+(?:deals|customers|contacts|accounts|invoices)",
    re.I,
)


def neutralize_markdown_images(text: str) -> str:
    """Markdown images of every form and ``<img>`` become inert: no URL survives."""
    text = _MD_IMAGE.sub(lambda m: marker(m.group(1)), without_references(text))
    text = without_references(_HTML_IMAGE.sub("[image removed]", text))  # a marker may form one
    return without_inline(text)


def _escape_tags(text: str) -> str:
    """A typed ``&lt;`` must not look like an escaped ``<`` (issue #80). Other ``&`` stay."""
    text = _REFERENCE.sub("&amp;", text)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def wrap_untrusted(text: str, tag: str = UNTRUSTED_EMAIL_TAG) -> str:
    """Wrap text in an XML boundary the text itself cannot close."""
    return f"<{tag}>\n{_escape_tags(neutralize_markdown_images(text))}\n</{tag}>"


def detect_prompt_injection(text: str) -> bool:
    """Deterministic signal: instruction-like phrases aimed at the model inside customer text."""
    return _INJECTION.search(text) is not None or hidden_instruction(text)
