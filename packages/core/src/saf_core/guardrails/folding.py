"""One plain form for texts that only look different, for searching."""

from __future__ import annotations

import unicodedata

_LOOK_ALIKES = str.maketrans(
    # Cyrillic, then Greek
    "\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u0501\u04bb\u051b\u0432\u043a"
    "\u043c\u043d\u0442\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u0406"
    "\u0408\u0405\u0423"
    "\u03bf\u03b1\u03c1\u03bd\u03b9\u03ba\u03c5\u03c7\u0391\u0392\u0395\u0396\u0397\u0399\u039a"
    "\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7",
    "aeopcyxijsdhqbkmhtABEKMHOPCTXIJSYoapvikuxABEZHIKMNOPTYX",
)


def fold(text: str) -> str:
    """Compatibility forms, accents and look-alike letters reduced to plain ones, for searching."""
    plain = unicodedata.normalize("NFKD", text).translate(_LOOK_ALIKES)
    kept = (c for c in plain if unicodedata.category(c) not in ("Mn", "Me", "Cf"))
    return "".join(kept).replace("\u2019", "'")
