"""Bangladeshi mobile numbers. Pure functions, no framework. The frontend has the same rules (src/lib/phone.ts)."""
import re

_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_NOISE = re.compile(r"[\s\-().]")
# +880 / 880 / 00880 followed by 1[3-9] and 8 more digits
_INTERNATIONAL = re.compile(r"^(?:\+|00)?880(1[3-9][0-9]{8})$")
# 01[3-9] and 8 more digits
_NATIONAL = re.compile(r"^0(1[3-9][0-9]{8})$")


def normalize_bd_phone(raw: str) -> str | None:
    """Return +8801XXXXXXXXX, or None when the text is not a Bangladeshi mobile number."""
    text = _NOISE.sub("", raw.translate(_BENGALI_DIGITS))
    match = _INTERNATIONAL.match(text) or _NATIONAL.match(text)
    return f"+880{match.group(1)}" if match else None


def mask_phone(phone: str) -> str:
    """+8801712345678 -> +88017••••678 (enough for the customer to recognise it, not enough to reuse)."""
    if len(phone) < 10:
        return "•" * len(phone)
    return phone[:6] + "•" * (len(phone) - 9) + phone[-3:]
