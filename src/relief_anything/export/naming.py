"""Text safety: ASCII file names and escaped XML attribute values.

Usage: ``safe_name(user_text)`` for every file or folder name,
``xml_attribute(text)`` for every value written into XML.
"""

from __future__ import annotations

import re  # filter characters
import unicodedata  # strip accents
from xml.sax.saxutils import quoteattr  # escape markup characters

MAX_NAME_LENGTH = 60  # leaves room for variant, size and printer suffixes
# German letters have a better ASCII form than dropping the accent.
TRANSLITERATION = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}
)
UNSAFE_RUN = re.compile(r"[^A-Za-z0-9._-]+")  # anything a file name avoids
DOT_RUN = re.compile(r"\.{2,}")  # ".." would look like a path step
# Characters that XML 1.0 forbids even in escaped form.
ILLEGAL_XML = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def safe_name(text: str, fallback: str = "relief") -> str:
    """Make a portable ASCII file name without any path parts.

    Args: text any user text; fallback name when nothing usable remains.
    Returns: name of letters, digits, '.', '_' and '-'.
    """
    composed = unicodedata.normalize("NFC", text).translate(TRANSLITERATION)
    decomposed = unicodedata.normalize("NFKD", composed)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii")
    # Separators collapse to one underscore; dots at the ends hide files.
    cleaned = DOT_RUN.sub(".", UNSAFE_RUN.sub("_", ascii_text)).strip("._-")
    return cleaned[:MAX_NAME_LENGTH].rstrip("._-") or fallback


def xml_attribute(text: str) -> str:
    """Quote a value for use as an XML attribute.

    Args: text any string.
    Returns: the escaped value including its surrounding quotes.
    """
    return quoteattr(ILLEGAL_XML.sub("", str(text)))
