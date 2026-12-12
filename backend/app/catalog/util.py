"""Small pure helpers for the public catalogue. No database and no web framework in here."""
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"

MAX_SEARCH_CHARS = 100
MAX_SEARCH_TERMS = 5
MAX_TERM_CHARS = 50

_CLOUD_NAME = re.compile(r"^[a-z0-9_-]{2,64}$")
# Letters, digits, "_" and "-" with "/" or "." between parts. No "..", no leading "/".
PUBLIC_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+(?:[./][A-Za-z0-9_-]+)*$")


def clean_search_text(raw: str | None) -> str | None:
    """Tidy what a visitor typed in the search box. Returns None when nothing useful is left.

    Whitespace becomes single spaces; control characters (including NUL, which PostgreSQL rejects)
    are dropped. Format characters such as the zero-width joiner are kept because Bangla needs them.
    """
    if raw is None:
        return None
    kept: list[str] = []
    for ch in raw:
        if ch.isspace():
            kept.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cs"):
            continue
        else:
            kept.append(ch)
    text = " ".join("".join(kept).split())[:MAX_SEARCH_CHARS].strip()
    return text or None


def split_terms(text: str | None) -> list[str]:
    """The words of a cleaned search text (at most MAX_SEARCH_TERMS, each cut to MAX_TERM_CHARS)."""
    if not text:
        return []
    return [word[:MAX_TERM_CHARS] for word in text.split()[:MAX_SEARCH_TERMS]]


def escape_like(term: str) -> str:
    """Make a word safe inside a LIKE/ILIKE pattern (use together with escape='\\')."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def discount_percent(price: Decimal, compare_at: Decimal | None) -> int:
    """Whole-number percent off, rounded half up. 0 when there is no real discount."""
    if compare_at is None or compare_at <= 0 or compare_at <= price:
        return 0
    percent = (compare_at - price) / compare_at * 100
    return int(percent.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def cloudinary_image_url(cloud_name: str | None, public_id: str | None, width: int) -> str | None:
    """Build a delivery URL from a Cloudinary public ID. The database stores only the ID, never a URL."""
    if not cloud_name or not public_id:
        return None
    if not _CLOUD_NAME.match(cloud_name) or not PUBLIC_ID_PATTERN.match(public_id):
        return None
    width = max(1, min(int(width), 4000))
    return f"https://res.cloudinary.com/{cloud_name}/image/upload/f_auto,q_auto,w_{width}/{quote(public_id, safe='/')}"
