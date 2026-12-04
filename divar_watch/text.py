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


# ---------------------------------------------------------------------------
# تشخیص کالای مشابه با عنوان‌های متفاوت
# ---------------------------------------------------------------------------
# برند/اصطلاح فارسی -> شکل استاندارد. عبارت‌های چندکلمه‌ای باید قبل از تک‌کلمه‌ای بیایند.
SYNONYMS: list[tuple[str, str]] = [
    ("پلی استیشن", "playstation"), ("پلی‌استیشن", "playstation"), ("ایکس باکس", "xbox"),
    ("مک بوک", "macbook"), ("لپ تاپ", "laptop"), ("لپتاپ", "laptop"), ("ال جی", "lg"),
    ("اچ پی", "hp"), ("سامسونگ", "samsung"), ("سامسونج", "samsung"), ("آیفون", "iphone"),
    ("ایفون", "iphone"), ("اپل", "apple"), ("شیائومی", "xiaomi"), ("شیاومی", "xiaomi"),
    ("هواوی", "huawei"), ("هوآوی", "huawei"), ("نوکیا", "nokia"), ("سونی", "sony"),
    ("ایسوس", "asus"), ("لنوو", "lenovo"), ("دل", "dell"), ("ریلمی", "realme"),
    ("پوکو", "poco"), ("آنر", "honor"), ("گلکسی", "galaxy"), ("ایرپاد", "airpods"),
    ("پرو", "pro"), ("مکس", "max"), ("پلاس", "plus"), ("اولترا", "ultra"), ("مینی", "mini"),
    ("لایت", "lite"), ("نوت", "note"), ("ایر", "air"),
    ("اسنوا", "snowa"), ("پارس خزر", "parskhazar"), ("بوش", "bosch"), ("پاناسونیک", "panasonic"),
    ("دوو", "daewoo"), ("ایران خودرو", "irankhodro"), ("پراید", "pride"), ("پژو", "peugeot"),
]
NOISE_TOKENS = frozenset({"galaxy", "apple", "samsung_"})  # در عنوان‌ها اغلب حذف/اضافه می‌شوند
STOPWORDS = frozenset("""
فروش فروشی فوری فوریی تمیز نو سالم کارکرده کارکرد درحد حد آکبند اکبند پلمپ ارزان قیمت مناسب یک دست دوم
اصل اصلی اوریجینال شیک بسیار خیلی عالی تخفیف حراج بدون رنگ شده است با و در از به برای را که عدد تا مدل
کیفیت ضمانت گارانتی کم همراه لوازم جدید استفاده مصرف تقریبا تقریباً حتما واقعی مشکی سفید قرمز آبی سبز زرد
رم ram طلایی نقره ای نقره‌ای خاکستری صورتی بنفش نارنجی قهوه‌ای کرم صدفی بی مشکل نقد اقساط معاوضه تعویض
""".split())
_NEW_RE = re.compile(r"آکبند|اکبند|پلمپ|sealed|نو\s+و\s+آکبند")
_GB_RE = re.compile(r"(\d+)\s*(?:گیگابایت|گیگ|gb|g)(?![a-z])")
_TB_RE = re.compile(r"(\d+)\s*(?:ترابایت|ترا|tb)(?![a-z])")
_TOKEN_RE = re.compile(r"[a-z]+\d+[a-z0-9]*|\d+[a-z]+\d*|[a-z]+|\d+|[\u0600-\u06FF]+")


def canonical_tokens(title: str) -> list[str]:
    """عنوان آگهی را به توکن‌های استاندارد (برند لاتین، ظرفیت، مدل) تبدیل می‌کند."""
    value = normalize_text(normalize_digits(title or ""))
    for fa, latin in SYNONYMS:
        value = re.sub(rf"(?<![\u0600-\u06FF]){re.escape(normalize_text(fa))}(?![\u0600-\u06FF])", f" {latin} ", value)
    value = re.sub(r"(?<![a-z0-9])(?:رم|ram)\s*(\d{1,2})(?!\d|\s*(?:gb|tb|گیگ|ترا))", r" \1gb ", value)  # «رم 8» = 8gb
    value = _TB_RE.sub(r" \1tb ", value)
    value = _GB_RE.sub(r" \1gb ", value)
    return _TOKEN_RE.findall(value)


def product_signature(title: str, category: str = "") -> dict[str, str]:
    """clean_title برای مقایسه فازی، block_key برای گروه‌بندی قطعی (دسته + وضعیت + مدل)."""
    raw = normalize_text(normalize_digits(title or ""))
    tokens = canonical_tokens(title)
    condition = "new" if _NEW_RE.search(raw) else "used"
    significant = [t for t in tokens if (t not in STOPWORDS and t not in NOISE_TOKENS and len(t) > 1) or t.isdigit()]
    model = sorted({t for t in significant if re.search(r"[a-z0-9]", t) and t not in STOPWORDS})
    words = [t for t in significant if not re.search(r"[a-z0-9]", t)]
    if model:
        block = f"{category}|{condition}|" + "+".join(model)
    else:
        block = f"{category}|{condition}|~{words[0] if words else 'misc'}"
    clean = " ".join(sorted(set(significant), key=significant.index))
    return {"clean_title": clean[:200], "block_key": block[:300], "condition": condition}


def search_query(clean_title: str, limit: int = 6) -> str:
    return " ".join(clean_title.split()[:limit])


# ---------------------------------------------------------------------------
# تاریخ شمسی و زمان تهران برای نمایش
# ---------------------------------------------------------------------------
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def to_fa(value) -> str:
    return str(value).translate(_FA_DIGITS)


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    g_dm = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + g_dm[gm - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    jm, jd = (1 + days // 31, 1 + days % 31) if days < 186 else (7 + (days - 186) // 30, 1 + (days - 186) % 30)
    return jy, jm, jd


def jalali_datetime(iso: str | None, with_time: bool = True) -> str:
    """زمان UTC ذخیره‌شده را به تاریخ شمسی و ساعت تهران تبدیل می‌کند."""
    if not iso:
        return "—"
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        moment = datetime.fromisoformat(iso)
        if moment.tzinfo is None:
            from datetime import UTC
            moment = moment.replace(tzinfo=UTC)
        local = moment.astimezone(ZoneInfo("Asia/Tehran"))
    except (ValueError, TypeError):
        return "—"
    jy, jm, jd = gregorian_to_jalali(local.year, local.month, local.day)
    text = f"{jy:04d}/{jm:02d}/{jd:02d}"
    if with_time:
        text += f" {local:%H:%M}"
    return to_fa(text)


def parse_relative_offset_hours(label: str | None) -> float | None:
    """«۳ ساعت پیش» -> 3.0 ؛ برای تخمین زمان واقعی انتشار هنگام اولین مشاهده."""
    if not label:
        return None
    clean = normalize_digits(label)
    if re.search(r"لحظاتی|دقایقی", clean):
        return 0.1
    match = re.search(r"(\d+)\s*(دقیقه|ساعت|روز)\s*پیش", clean)
    if match:
        return int(match.group(1)) * {"دقیقه": 1 / 60, "ساعت": 1, "روز": 24}[match.group(2)]
    if "دیروز" in clean:
        return 24.0
    if "امروز" in clean:
        return 6.0
    return None
