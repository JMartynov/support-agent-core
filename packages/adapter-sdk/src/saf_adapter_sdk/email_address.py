"""What an e-mail address looks like, with letters of any script in the name and in the domain
(issues #209, #199). The one definition for the masking, the audit check, the prompt check, the
Conformance Suite and the simulator. It reads a run of characters once (linear on hostile text,
issue #58).
"""

from __future__ import annotations

import re

#: Accents, vowel signs and similar marks that belong to a letter but are no letter for ``\\w``.
_MARKS = (
    r"\u0300-\u036f\u0483-\u0487\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7\u0610-\u061a"
    r"\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed\u0711\u0730-\u074a"
    r"\u07a6-\u07b0\u07eb-\u07f3\u08d3-\u08e1\u08e3-\u0963\u0966-\u0dff\u0f71-\u0f84"
    r"\u0f90-\u0fbc\u200c\u200d"
)
#: Scripts in which a word of the sentence can stand directly before or after an address, without
#: a space: Thai, Lao, Burmese, Khmer, Japanese, Chinese and Korean.
JOINED = (
    r"\u0e00-\u0eff\u1000-\u1049\u1050-\u109f\u1100-\u11ff\u1780-\u17d3\u3005-\u3007\u3041-\u30ff"
    r"\u3130-\u318f\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
    r"\uff66-\uff9f\U00020000-\U0003ffff"
)
#: No letter for ``\w``, or one that joins its neighbours to a single word, and the wide "@".
UNUSUAL = rf"[{_MARKS}{JOINED}\uff20\ufe6b]"
NAME = rf"[\w.%+\-{_MARKS}{JOINED}]"
_LETTER = rf"(?![\d_])[\w{_MARKS}{JOINED}]"
_SEPARATE = rf"(?![{JOINED}])"
#: The sign as Japanese and Chinese keyboards write it, too.
_AT = r"[@\uff20\ufe6b]"
#: A last part such as "xn--p1ai", the encoded form of a name in another script.
_ENCODED = r"[Xx][Nn]--[A-Za-z0-9\-]++"
#: First without the joined scripts, so that the sentence after "name@example.com" stays readable;
#: then with them. There the last part has at most eight characters: a sentence can follow it.
DOMAIN = (
    rf"{_AT}(?:(?:{_SEPARATE}(?!_)[\w.\-{_MARKS}])+\.(?:{_ENCODED}|(?:{_SEPARATE}{_LETTER}){{2,}}+)(?!\.[{JOINED}]{{1,8}}(?![{JOINED}]))"
    rf"|(?:(?!_)[\w.\-{_MARKS}{JOINED}])+\.(?:[A-Za-z]{{2,}}|(?:{_SEPARATE}{_LETTER}){{2,}}|(?:{_LETTER}){{2,8}}))"
)
#: Is there an address? Searched from the start of a run of name characters only.
EMAIL = re.compile(rf"(?<!{NAME}){NAME}++{DOMAIN}")
