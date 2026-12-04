"""تفکیک آگهی‌های ناپدیدشده: فروش محتمل، حذف، منقضی، بازنشر یا نامشخص.

هیچ‌کدام از این برچسب‌ها «اثبات» فروش نیستند؛ دیوار وضعیت فروش را منتشر نمی‌کند. این ماژول با چند
نشانهٔ قابل‌توضیح یک امتیاز ۰ تا ۱۰۰ می‌دهد و دلیل هر تصمیم را کنار آن ذخیره می‌کند تا در
داشبورد و اکسل دیده شود. وزن‌ها تجربی‌اند؛ با برچسب‌گذاری دستی (فروخته شد / نشد) در صفحهٔ
«تشخیص فروش» می‌توان دقت واقعی را اندازه گرفت.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from rapidfuzz import fuzz

from .database import Database

SOLD_THRESHOLD = 65
DELETED_THRESHOLD = 45
LABELS = {"sold_likely": "فروش محتمل", "uncertain": "نامشخص", "deleted": "حذف‌شده",
          "expired": "منقضی‌شده", "reposted": "بازنشر"}


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def lifetime_hours(row: dict[str, Any]) -> float | None:
    """مدت حضور آگهی تا ناپدیدشدن (ساعت)؛ از زمان انتشار تخمینی، وگرنه اولین مشاهده."""
    born = _dt(row.get("published_at_est")) or _dt(row.get("first_seen"))
    gone = _dt(row.get("vanished_at_est")) or _dt(row.get("missing_since"))
    if not born or not gone:
        return None
    return max(0.0, (gone - born).total_seconds() / 3600)


def effective_outcome(row: dict[str, Any]) -> str | None:
    manual = row.get("manual_outcome")
    if manual == "sold":
        return "sold_likely"
    if manual == "not_sold":
        return "deleted"
    return row.get("outcome")


def _price_close(a: int | None, b: int | None, tolerance: float) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= tolerance * max(a, b)


def classify_all(db: Database, now: datetime | None = None, cfg: dict[str, object] | None = None) -> dict[str, int]:
    cfg = cfg or db.config()
    now = now or datetime.now(UTC)
    lifetime_h = float(cfg["ad_lifetime_days"]) * 24
    window = timedelta(days=float(cfg["repost_window_days"]))
    rows = db.listings()
    by_block: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    first_scan: dict[str, datetime] = {}
    for r in rows:
        by_block[(r["city"], r.get("block_key") or "")].append(r)
        seen = _dt(r["first_seen"])
        if seen and (r["source_key"] not in first_scan or seen < first_scan[r["source_key"]]):
            first_scan[r["source_key"]] = seen
    price_pool: dict[tuple[str, str], list[tuple[str, int]]] = {
        k: [(x["ad_id"], x["price_toman"]) for x in v if x.get("price_toman")] for k, v in by_block.items()}

    results: list[dict[str, Any]] = []
    for row in rows:
        if row["status"] != "missing" or row.get("outcome_final"):
            continue
        gone = _dt(row.get("vanished_at_est")) or _dt(row.get("missing_since"))
        if gone is None:
            continue
        age = lifetime_hours(row)
        reasons: list[str] = []
        score = 50
        repost_of: str | None = None
        group = by_block[(row["city"], row.get("block_key") or "")]

        # ۱) بازنشر: آگهی تقریباً یکسان که اطراف زمان ناپدیدشدن ظاهر شده است
        born_seen = _dt(row["first_seen"])
        lookalikes: list[dict[str, Any]] = []
        for other in group:
            if other["ad_id"] == row["ad_id"]:
                continue
            other_seen = _dt(other["first_seen"])
            if other_seen is None or born_seen is None or other_seen <= born_seen:
                continue
            last_seen = _dt(row["last_seen"]) or gone
            if not (last_seen - timedelta(days=1) <= other_seen <= gone + window):
                continue
            ratio = fuzz.ratio(str(row["normalized_title"]), str(other["normalized_title"]))
            if ratio >= 85 and (_price_close(row.get("price_toman"), other.get("price_toman"), 0.10)
                                or (row.get("price_toman") is None and other.get("price_toman") is None)):
                lookalikes.append({**other, "_ratio": ratio})
        # بازنشر فقط وقتی قابل‌اتکاست که یک یا دو آگهی تقریباً دقیقاً یکسان (عنوان و قیمت) پیدا شود.
        # اگر چند آگهی یکسان هست، کالا پرفروش/عمومی است و فروشنده‌های مختلف عنوان مشابه می‌نویسند.
        strong = [o for o in lookalikes if o["_ratio"] >= 95 and _price_close(row.get("price_toman"), o.get("price_toman"), 0.01)]
        if strong and len(lookalikes) <= 2:
            repost_of = strong[0]["ad_id"]
            results.append({"ad_id": row["ad_id"], "outcome": "reposted", "score": 10, "final": True,
                            "repost_of": repost_of,
                            "reasons": ["آگهی تقریباً یکسان با همین قیمت پس از ناپدیدشدن دوباره منتشر شده است"]})
            continue
        if 1 <= len(lookalikes) <= 2:
            score -= 15
            reasons.append("آگهی مشابه نزدیک به زمان ناپدیدشدن دیده شده؛ احتمال بازنشر یا فروشندهٔ دیگر")

        # ۲) انقضا: عمر آگهی نزدیک سقف مجاز
        bootstrap = (row.get("published_at_est") is None
                     and born_seen is not None
                     and born_seen <= first_scan.get(row["source_key"], born_seen) + timedelta(hours=2))
        if age is not None and not bootstrap and age >= 0.9 * lifetime_h:
            results.append({"ad_id": row["ad_id"], "outcome": "expired", "score": 10, "final": True, "repost_of": None,
                            "reasons": [f"عمر آگهی ({age / 24:.0f} روز) به سقف {lifetime_h / 24:.0f} روزه رسیده است"]})
            continue

        # ۳) امتیاز فروش
        if bootstrap:
            score -= 10
            reasons.append("سن آگهی هنگام شروع رصد نامعلوم بود (ممکن است قبلاً منقضی شده باشد)")
        elif age is not None:
            if age < 1:
                score -= 25
                reasons.append("کمتر از یک ساعت پس از انتشار حذف شده؛ بیشتر شبیه اشتباه یا ویرایش است")
            elif age < 0.8 * lifetime_h:
                score += 10
                reasons.append("در بازهٔ عادی عمر آگهی ناپدید شده است")
            else:
                score -= 10
                reasons.append("نزدیک پایان عمر مجاز آگهی ناپدید شده؛ احتمال انقضا")

        pool = [p for ad, p in price_pool.get((row["city"], row.get("block_key") or ""), []) if ad != row["ad_id"]]
        price = row.get("price_toman")
        if price is None:
            score -= 10
            reasons.append("قیمت ندارد (توافقی)؛ نشانهٔ فروش ضعیف‌تر است")
        elif len(pool) >= 3:
            ratio = price / statistics.median(pool)
            if ratio <= 1.05:
                score += 15
                reasons.append("قیمت برابر یا کمتر از قیمت متداول کالای مشابه بوده")
            elif ratio <= 1.3:
                score += 5
                reasons.append("قیمت کمی بالاتر از متداول بوده")
            elif ratio > 1.5:
                score -= 15
                reasons.append("قیمت بسیار بالاتر از متداول بوده؛ حذف به‌خاطر انصراف محتمل‌تر است")
        first_price = row.get("price_first")
        if price and first_price and first_price > price * 1.05:
            score += 5
            reasons.append("فروشنده پیش از ناپدیدشدن قیمت را کاهش داده است")

        if row.get("missing_reason") in ("http_404", "http_410"):
            score += 10
            reasons.append("صفحهٔ آگهی مستقیماً ۴۰۴/۴۱۰ برگرداند")
        elif row.get("missing_reason") == "absent_from_list":
            reasons.append("ناپدیدشدن از روی دو اسکن کامل فهرست تأیید شده است")

        score = max(0, min(100, score))
        outcome = "sold_likely" if score >= SOLD_THRESHOLD else "deleted" if score < DELETED_THRESHOLD else "uncertain"
        results.append({"ad_id": row["ad_id"], "outcome": outcome, "score": score,
                        "final": now - gone >= window, "repost_of": None, "reasons": reasons})
    if results:
        db.save_outcomes(results)
    counts: dict[str, int] = defaultdict(int)
    for r in results:
        counts[r["outcome"]] += 1
    return dict(counts)


def precision_report(db: Database) -> dict[str, Any]:
    """مقایسهٔ برچسب خودکار با برچسب‌های دستی کاربر (برای سنجش دقت واقعی)."""
    labelled = [r for r in db.listings("missing") if r.get("manual_outcome")]
    sold_auto = [r for r in labelled if r.get("outcome") == "sold_likely"]
    confirmed = [r for r in sold_auto if r["manual_outcome"] == "sold"]
    missed = [r for r in labelled if r.get("outcome") != "sold_likely" and r["manual_outcome"] == "sold"]
    return {"labelled": len(labelled), "auto_sold_labelled": len(sold_auto), "auto_sold_confirmed": len(confirmed),
            "precision": round(len(confirmed) / len(sold_auto) * 100, 1) if sold_auto else None,
            "missed_sales": len(missed)}
