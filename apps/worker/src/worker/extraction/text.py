import re

_SPACES = re.compile(r"[ \t\f\v\u00a0]+")
# Three or more spaces separate layout columns (e.g. a label and its amount); keep them visible.
_COLUMN_GAP = re.compile(r"[ \t\f\v\u00a0]{3,}")
COLUMN_SEPARATOR = "    "
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Normalises extracted text and removes characters PostgreSQL cannot store."""
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = (
        COLUMN_SEPARATOR.join(
            _SPACES.sub(" ", part).strip() for part in _COLUMN_GAP.split(line)
        ).strip()
        for line in text.split("\n")
    )
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def meaningful_length(text: str) -> int:
    return sum(1 for char in text if char.isalnum())
