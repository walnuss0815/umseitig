"""Name folding shared by the place database build script and the lookup (stdlib only)."""

import re
import unicodedata

# letters NFKD does not split into base letter and accent
EXTRA = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ð": "d", "æ": "ae", "œ": "oe"})
# whitespace and dash punctuation (hyphen, non-breaking hyphen, en/em dash, minus)
SEPARATORS = re.compile(r"[\s\-\u2010-\u2015\u2212]+")


def normalise(name: str) -> str:
    """Folds accents (ü→u, not ue), case and ß→ss, and collapses spaces and hyphens."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    folded = stripped.casefold().replace("ß", "ss").translate(EXTRA)
    return SEPARATORS.sub(" ", folded).strip()


# ’ ʼ ‘, the backtick and ´ all become '
APOSTROPHES = str.maketrans("\u2019\u02bc\u2018\u0060\u00b4", "'''''")


def place_key(text: str) -> str:
    """`normalise` for custom places; apostrophes fold first (NFKD splits ´ into two chars)."""
    return normalise(text.translate(APOSTROPHES))
