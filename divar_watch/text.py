from __future__ import annotations

import re
import unicodedata

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_digits(value: str) -> str:
    return value.translate(_DIGITS)


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    value = value.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه").replace("ة", "ه")
    value = value.replace("‌", " ").replace("ـ", " ").lower()
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def parse_price_toman(text: str) -> int | None:
    clean = normalize_digits(text or "")
    if any(token in clean for token in ("توافقی", "رایگان", "مجانی")):
        return None
    matches = list(re.finditer(
        r"([0-9][0-9,٬.]*)(?:\s*(میلیارد|میلیون|هزار))?\s*(تومان|تومن|ریال)", clean
    ))
    if not matches:
        return None
    match = matches[-1]
    digits = re.sub(r"\D", "", match.group(1))
    if not digits:
        return None
    amount = int(digits)
    amount *= {"میلیارد": 1_000_000_000, "میلیون": 1_000_000, "هزار": 1_000}.get(match.group(2), 1)
    if match.group(3) == "ریال":
        amount //= 10
    return amount or None


def parse_relative_publish_label(text: str) -> str | None:
    clean = normalize_digits(text or "")
    match = re.search(r"لحظاتی پیش|دقایقی پیش|\d+\s*(?:دقیقه|ساعت|روز) پیش|دیروز|امروز", clean)
    return match.group(0) if match else None
