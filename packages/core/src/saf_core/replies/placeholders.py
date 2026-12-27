"""Placeholders in angle brackets, such as ``<port>`` or ``<server name>`` (issue #142).

They are text, not markup, when the customer or a cited public article wrote the same words and a
browser would not read them as an element: the first word is no element name, and nothing but plain
words follows. Both connectors send a reply as text, so the brackets are shown.
"""

from __future__ import annotations

import re

#: Up to four plain words. No quote, "=", ":", "/" or "!": no attribute, closing tag or comment.
_PLACEHOLDER = re.compile(
    r"<([a-z][a-z0-9]{0,30})((?:[ _-][a-z0-9]{1,30}){0,3})>",
    re.I,
)
#: HTML (also obsolete), SVG and MathML elements, in small letters.
_ELEMENT_NAMES = """
a abbr acronym address applet area article aside audio b base basefont bdi bdo bgsound big blink
blockquote body br button canvas caption center cite code col colgroup command content data datalist
dd del details dfn dialog dir div dl dt element em embed fieldset figcaption figure font footer form
frame frameset h1 h2 h3 h4 h5 h6 head header hgroup hr html i iframe image img input ins isindex kbd
keygen label legend li link listing main map mark marquee math menu menuitem meta meter multicol nav
nextid nobr noembed noframes noscript object ol optgroup option output p param picture plaintext
portal pre progress q rb rp rt rtc ruby s samp script search section select shadow slot small source
spacer span strike strong style sub summary sup svg table tbody td template textarea tfoot th thead
time title tr track tt u ul var video wbr xml xmp
animate animatemotion animatetransform circle clippath defs desc ellipse filter foreignobject g
line lineargradient marker mask metadata mpath path pattern polygon polyline radialgradient rect set
stop switch symbol text textpath tspan use view
annotation maction merror mfrac mglyph mi mmultiscripts mn mo mover mpadded mphantom mprescripts
mroot mrow ms mspace msqrt mstyle msub msubsup msup mtable mtd mtext mtr munder munderover none
semantics
"""
_ELEMENTS = frozenset(_ELEMENT_NAMES.split())
_HANDLER = re.compile(r"[ _-]on[a-z]", re.I)


def _words(found: re.Match[str]) -> str:
    return found.group().lower()


def _is_text(found: re.Match[str]) -> bool:
    return found.group(1).lower() not in _ELEMENTS and not _HANDLER.search(found.group(2))


def without_known_placeholders(text: str, known: str) -> str:
    """``text`` without the placeholders that ``known`` (the customer's messages and the cited
    public articles) holds too. Both are folded."""
    seen = {_words(m) for m in _PLACEHOLDER.finditer(known) if _is_text(m)}
    return _PLACEHOLDER.sub(lambda m: " " if _words(m) in seen else m.group(), text)
