"""Company names and references in one form, so that different spellings can be compared."""

import re
import unicodedata

_LEGAL_FORMS = set(
    "ab ag as asa bhd bv co company corp corporation gmbh inc incorporated kg limited llc llp "
    "ltd nv oy plc private pte pty pvt sa sarl sdn spa srl".split()
)


def normalise_name(name: str) -> str:
    """'Harbour Crest Marine Supplies Ltd.' -> 'harbour crest marine supplies'"""
    text = unicodedata.normalize("NFKD", name.replace("ß", "ss")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c)).replace("&", " and ")
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"(?<=\b\w)\.(?=\w\b)", "", text)  # B.V. -> BV
    words = re.sub(r"[^\w]+", " ", text).split()
    core = [w for w in words if w not in _LEGAL_FORMS]
    return " ".join(core or words)


def reference_key(value: str | None) -> str | None:
    """'SG-12 34' and 'sg1234' are the same reference."""
    return re.sub(r"[^a-z0-9]", "", value.lower()) or None if value else None
