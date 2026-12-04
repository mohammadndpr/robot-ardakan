"""ساخت پایگاه دادهٔ نمایشی (ساختگی) با ۲۱ روز رصد هر ۳ ساعت برای دیدن داشبورد و گزارش.

استفاده:  python -m scripts.seed_demo /tmp/demo/demo.sqlite3
فقط برای آزمایش است؛ داده‌ها واقعی نیستند.
"""
from __future__ import annotations

import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from divar_watch.classify import classify_all
from divar_watch.database import Database
from divar_watch.text import normalize_text

# (عنوان‌های متفاوت، دسته، قیمت اردکان، قیمت تهران، میانهٔ ساعت فروش، آگهی در روز)
PRODUCTS = [
    (["گوشی سامسونگ A52 128 گیگ", "Samsung Galaxy A52 128GB تمیز", "سامسونگ a52 ۱۲۸ گیگ فروش فوری"], "موبایل", 9_800_000, 7_400_000, 14, 2.2),
    (["آیفون 13 128 گیگ", "iPhone 13 128GB اصلی", "ایفون ۱۳ ۱۲۸ گیگابایت"], "موبایل", 32_000_000, 27_500_000, 20, 1.6),
    (["شیائومی ردمی نوت 11 128 گیگ", "Xiaomi Redmi Note 11 128GB"], "موبایل", 6_900_000, 6_700_000, 40, 1.4),
    (["لپ تاپ ایسوس X515 رم 8", "Asus X515 laptop 8GB"], "لپ‌تاپ", 17_500_000, 14_200_000, 30, 0.9),
    (["پلی استیشن 4 اسلیم 1 ترابایت", "PS4 Slim 1TB دسته اضافه"], "کنسول بازی", 14_500_000, 11_800_000, 18, 1.0),
    (["یخچال ساید بای ساید ایکس ویژن", "یخچال ساید ایکس‌ویژن سفید"], "لوازم خانگی", 42_000_000, 40_500_000, 90, 0.5),
    (["دوچرخه ۲۶ المپیا", "دوچرخه المپیا سایز 26 کم‌کارکرد"], "ورزش", 4_200_000, 3_800_000, 55, 0.7),
    (["ماشین لباسشویی اسنوا ۸ کیلو", "لباسشویی snowa 8 کیلویی"], "لوازم خانگی", 21_000_000, 19_800_000, 70, 0.6),
    (["هدفون ایرپاد پرو", "Apple AirPods Pro اصل"], "لوازم جانبی", 6_300_000, 4_600_000, 10, 1.1),
    (["تلویزیون سامسونگ 50 اینچ 4K", "Samsung 50 inch 4K TV"], "تلویزیون", 19_000_000, 17_300_000, 45, 0.6),
]


def build(path: Path, days: int = 21, seed: int = 7) -> Database:
    rnd = random.Random(seed)
    db = Database(path)
    end = datetime.now(UTC).replace(microsecond=0)
    start = end - timedelta(days=days)
    ads: list[dict] = []
    n = 0
    for pi, (titles, cat, p_home, p_teh, med_h, per_day) in enumerate(PRODUCTS):
        t = start - timedelta(days=2)
        while t < end:
            t += timedelta(hours=rnd.expovariate(per_day / 24))
            n += 1
            price = int(p_home * rnd.uniform(0.92, 1.12) / 50_000) * 50_000
            roll = rnd.random()
            life = rnd.expovariate(1 / med_h) * 1.3
            kind = "sold" if roll < .62 else "deleted" if roll < .80 else "repost" if roll < .92 else "stale"
            if kind == "deleted":
                life = rnd.choice([0.4, 0.7, rnd.uniform(5, 200)])
            if kind == "stale":
                life = 24 * 40
            ads.append({"id": f"h{n}", "p": pi, "city": "اردکان", "cat": cat, "price": price, "born": t,
                        "title": rnd.choice(titles) + rnd.choice(["", "", " تمیز", " فوری", " در حد نو"]),
                        "gone": t + timedelta(hours=life), "kind": kind})
            if kind == "repost" and t + timedelta(hours=life) < end:
                n += 1
                ads.append({"id": f"h{n}", "p": pi, "city": "اردکان", "cat": cat, "price": price,
                            "born": t + timedelta(hours=life + rnd.uniform(1, 5)), "title": ads[-1]["title"],
                            "gone": t + timedelta(hours=life + 24 * 9), "kind": "stale"})
        for _ in range(7):   # آگهی‌های پایدار تهران
            n += 1
            ads.append({"id": f"t{n}", "p": pi, "city": "تهران", "cat": "کالای دیجیتال", "born": start,
                        "price": int(p_teh * rnd.uniform(0.9, 1.15) / 50_000) * 50_000, "title": rnd.choice(titles),
                        "gone": end + timedelta(days=9), "kind": "stale"})
    step = timedelta(hours=3)
    t, prev, scan_no = start, None, 0
    first_scan = True
    while t <= end:
        at = t.isoformat()
        live = [a for a in ads if a["born"] <= t < a["gone"] and (a["city"] == "اردکان" or scan_no % 4 == 0)]
        items = []
        for a in live:
            age_h = (t - a["born"]).total_seconds() / 3600
            label = None if first_scan and rnd.random() < .5 else (
                f"{int(age_h)} ساعت پیش" if age_h < 24 and age_h >= 1 else "لحظاتی پیش" if age_h < 1 else f"{int(age_h // 24)} روز پیش")
            src = ("ardakan-" if a["city"] == "اردکان" else "tehran-") + str(a["p"] % 4)
            items.append({"ad_id": a["id"], "source_key": src, "city": a["city"], "category": a["cat"], "title": a["title"],
                          "normalized_title": normalize_text(a["title"]), "price_toman": a["price"], "published_label": label,
                          "url": f"https://divar.ir/v/demo/{a['id']}", "cat_depth": 1})
        db.upsert_many(items, at)
        if prev is not None:
            for a in ads:
                if a["city"] == "اردکان" and prev <= a["gone"] < t and a["born"] <= prev:
                    db.mark_one_missing(a["id"], at, "http_404", 404)
        prev, t, scan_no, first_scan = t, t + step, scan_no + 1, False
    classify_all(db, end)
    db.upsert_catalog([{"key": f"ardakan-demo-{i}", "name": f"اردکان - {c}", "city": "اردکان", "category": c,
                        "url": f"https://divar.ir/s/ardakan/demo-{i}", "parent_key": "ardakan-electronic-devices"}
                       for i, c in enumerate(sorted({p[1] for p in PRODUCTS}))])
    db.mark_run("home", end.isoformat())
    db.mark_run("compare", (end - timedelta(hours=5)).isoformat())
    db.mark_run("discovery", (end - timedelta(days=2)).isoformat())
    db.record_settings({"last_duration_home": 2150, "last_duration_compare": 3900})
    return db


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "data/demo.sqlite3")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    d = build(target)
    print(d.storage_stats())
