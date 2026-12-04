from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

from divar_watch.catalog import effective_sources, parse_category_links, targeted_rows
from divar_watch.classify import classify_all, precision_report
from divar_watch.config import Settings
from divar_watch.database import Database
from divar_watch.export import export_report
from divar_watch.market import analysis_snapshot, build_clusters
from divar_watch.text import jalali_datetime, normalize_text, product_signature

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).replace(microsecond=0).isoformat()


def item(ad_id, title, city="اردکان", price=8_000_000, category="موبایل", label=None, source=None, depth=0):
    return {"ad_id": ad_id, "source_key": source or ("ardakan-m" if city == "اردکان" else "tehran-m"), "city": city,
            "category": category, "title": title, "normalized_title": normalize_text(title), "price_toman": price,
            "published_label": label, "url": f"https://divar.ir/v/{ad_id}", "cat_depth": depth}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def seed_market(self, extra_home_active=0):
        """بازار ساختگی: ۶ فروش سریع (زیر ۲۴ ساعت)، قیمت اردکان ≈ ۸ میلیون، تهران ≈ ۶ میلیون."""
        db = self.db
        # آگهی «قدیمی» برای اینکه اولین اسکن (bootstrap) از داده‌های اصلی جدا باشد
        db.upsert_listing(item("boot", "گوشی دیگر X1", price=1_000_000, category="دیگر"), ago(24 * 20))
        words = ["تمیز", "فروش فوری با کارتن", "در حد نو بدون خط و خش", "اصل شرکتی", "دو سیم کارت کارکرد کم", "قیمت مناسب"]
        for i in range(6):
            t0 = 24 * 5 - i * 10
            title = f"گوشی سامسونگ A52 128 گیگ {words[i]}"
            db.upsert_listing(item(f"s{i}", title, price=8_000_000 + i * 300_000), ago(t0))
            db.upsert_listing(item(f"s{i}", title, price=8_000_000 + i * 300_000), ago(t0 - 3))
            db.mark_one_missing(f"s{i}", ago(t0 - 9), "http_404", 404)
        for i in range(extra_home_active):
            db.upsert_listing(item(f"h{i}", "Samsung Galaxy A52 128GB", price=8_100_000), ago(2))
        for i in range(4):
            db.upsert_listing(item(f"t{i}", "Samsung A52 128GB", city="تهران", price=6_000_000 + i * 100_000,
                                   category="کالای دیجیتال"), ago(3))
        classify_all(db, NOW)


class SignatureTests(unittest.TestCase):
    def test_variants_share_block_but_models_stay_apart(self):
        a = product_signature("گوشی سامسونگ A52 128 گیگ تمیز", "موبایل")["block_key"]
        b = product_signature("Samsung Galaxy A52 128GB", "موبایل")["block_key"]
        c = product_signature("iPhone 13 Pro Max 256GB", "موبایل")["block_key"]
        d = product_signature("آیفون 13 256 گیگ", "موبایل")["block_key"]
        e = product_signature("آیفون 13 پرو مکس ۲۵۶ گیگ", "موبایل")["block_key"]
        self.assertEqual(a, b)
        self.assertEqual(c, e)
        self.assertNotEqual(c, d)

    def test_sealed_is_separate_from_used(self):
        self.assertNotEqual(product_signature("iPhone 13 128GB آکبند", "m")["block_key"],
                            product_signature("iPhone 13 128GB", "m")["block_key"])

    def test_jalali(self):
        self.assertTrue(jalali_datetime("2026-12-04T10:00:00+00:00").startswith("۱۴۰۵/۰۹/۱۳"))


class SaleDetectionTests(Base):
    def test_sold_vs_deleted_vs_expired_vs_reposted(self):
        db = self.db
        db.upsert_listing(item("boot", "گوشی اولیه"), ago(24 * 40))             # تعیین اولین اسکن منبع
        for i in range(4):                                                         # قیمت متداول ۸ میلیون
            db.upsert_listing(item(f"ref{i}", "سامسونگ A52 128 گیگ", price=8_000_000), ago(1))
        # فروش محتمل: ۳۰ ساعت، قیمت متداول، ۴۰۴
        db.upsert_listing(item("sold", "سامسونگ A52 128 گیگ", label="۲ ساعت پیش"), ago(40))
        db.mark_one_missing("sold", ago(10), "http_404", 404)
        # حذف زودهنگام: ۲۰ دقیقه
        db.upsert_listing(item("quick", "سامسونگ A52 128 گیگ"), ago(5))
        db.mark_one_missing("quick", ago(4.67), "http_404", 404)
        # منقضی: برچسب «۳۰ روز» ← عمر بیش از ۲۷ روز
        db.upsert_listing(item("old", "سامسونگ A52 128 گیگ", label="۳۰ روز پیش"), ago(24))
        db.mark_one_missing("old", ago(1), "http_404", 404)
        # بازنشر: همان عنوان/قیمت با شناسهٔ جدید
        db.upsert_listing(item("rep1", "فروش فوری گوشی تمیز موبایل مدل A52", price=9_900_000), ago(30))
        db.mark_one_missing("rep1", ago(20), "http_404", 404)
        db.upsert_listing(item("rep2", "فروش فوری گوشی تمیز موبایل مدل A52", price=9_900_000), ago(19))
        classify_all(db, NOW)
        rows = {r["ad_id"]: r for r in db.listings()}
        self.assertEqual(rows["sold"]["outcome"], "sold_likely")
        self.assertIn(rows["quick"]["outcome"], ("deleted", "uncertain"))
        self.assertNotEqual(rows["quick"]["outcome"], "sold_likely")
        self.assertEqual(rows["old"]["outcome"], "expired")
        self.assertEqual(rows["rep1"]["outcome"], "reposted")
        self.assertEqual(rows["rep1"]["repost_of"], "rep2")
        self.assertTrue(json.loads(rows["sold"]["outcome_reasons"]))  # دلیل قابل‌نمایش ذخیره شده

    def test_popular_identical_titles_from_different_sellers_are_not_reposts(self):
        db = self.db
        db.upsert_listing(item("boot", "گوشی اولیه"), ago(24 * 40))
        for i in range(5):    # پنج فروشندهٔ مختلف، عنوان یکسان، قیمت‌های کمی متفاوت
            db.upsert_listing(item(f"p{i}", "سامسونگ A52 128 گیگ", price=8_000_000 + i * 250_000), ago(60 - i * 8))
            db.mark_one_missing(f"p{i}", ago(40 - i * 8), "http_404", 404)
        classify_all(db, NOW)
        self.assertFalse([r for r in db.listings() if r["outcome"] == "reposted"])

    def test_provisional_until_repost_window_passes(self):
        db = self.db
        db.upsert_listing(item("boot", "x گوشی"), ago(24 * 40))
        for i in range(4):
            db.upsert_listing(item(f"r{i}", "سامسونگ A52 128 گیگ"), ago(1))
        db.upsert_listing(item("s", "سامسونگ A52 128 گیگ", label="۱ ساعت پیش"), ago(30))
        db.mark_one_missing("s", ago(10), "http_404", 404)
        classify_all(db, NOW)
        self.assertEqual(db.listings("missing")[0]["outcome_final"], 0)      # هنوز ۷ روز نگذشته
        classify_all(db, NOW + timedelta(days=8))
        self.assertEqual(db.listings("missing")[0]["outcome_final"], 1)

    def test_bootstrap_listing_is_not_counted_as_fast_sale(self):
        db = self.db
        db.upsert_listing(item("a", "گوشی"), ago(10))        # اولین اسکن؛ سن نامعلوم
        db.mark_one_missing("a", ago(9), "http_404", 404)
        classify_all(db, NOW)
        self.assertNotEqual(db.listings("missing")[0]["outcome"], "sold_likely")

    def test_manual_label_overrides_and_precision(self):
        self.seed_market()
        ad = db_ad = self.db.listings("missing")[0]["ad_id"]
        self.db.set_manual_outcome(ad, "not_sold")
        rep = precision_report(self.db)
        self.assertEqual(rep["labelled"], 1)
        self.assertEqual(rep["precision"], 0.0)

    def test_absence_needs_two_complete_scans(self):
        db = self.db
        db.upsert_listing(item("a", "گوشی A"), ago(5))
        db.upsert_listing(item("b", "گوشی B"), ago(5))
        self.assertEqual(db.bump_absent("ardakan-m", {"b"}), [])
        self.assertEqual(db.bump_absent("ardakan-m", {"b"}), ["a"])
        db.upsert_listing(item("a", "گوشی A"), ago(1))          # دوباره دیده شد → شمارنده صفر
        self.assertEqual(db.bump_absent("ardakan-m", {"b"}), [])


class MarketTests(Base):
    def test_ranking_buy_price_and_speed(self):
        self.seed_market(extra_home_active=2)
        snap = analysis_snapshot(self.db, NOW)
        top = snap["opportunities"]
        self.assertTrue(top, "باید حداقل یک فرصت پیدا شود")
        c = top[0]
        self.assertEqual(c["sold_count"], 6)
        self.assertLess(c["median_hours"], 24)
        self.assertEqual(c["share_lt24"], 100.0)
        self.assertAlmostEqual(c["typical_price"], 8_100_000, delta=600_000)
        self.assertEqual(c["tehran_median"], 6_150_000)
        expected_buy = c["typical_price"] * 0.95 / 1.15
        self.assertAlmostEqual(c["buy_max"], expected_buy, delta=10_000)
        self.assertEqual(c["buy_max"] % 10_000, 0)
        self.assertGreater(c["gap_pct"], 25)
        self.assertEqual(c["kind"], "خرید از تهران و فروش در اردکان")
        self.assertEqual(c["confidence"], "بالا")
        self.assertLessEqual(len(top), 30)
        # آگهی‌های «Samsung Galaxy A52 128GB» اردکان و «سامسونگ A52» همان خوشه‌اند
        self.assertEqual(len([k for k, v in build_clusters(snap["listings"]).items() if "a52" in k]), 1)

    def test_cheaper_in_tehran_beats_no_gap(self):
        self.seed_market()
        db = self.db
        for i in range(6):   # کالای دوم: فروش سریع ولی بدون ارزانی در تهران
            db.upsert_listing(item(f"p{i}", "آیفون 11 64 گیگ", price=12_000_000), ago(100 - i * 5))
            db.mark_one_missing(f"p{i}", ago(90 - i * 5), "http_404", 404)
        db.upsert_listing(item("pt", "iPhone 11 64GB", city="تهران", price=12_500_000, category="کالای دیجیتال"), ago(2))
        classify_all(db, NOW)
        snap = analysis_snapshot(db, NOW)
        titles = [c["clean_title"] for c in snap["opportunities"]]
        self.assertIn("samsung a52 128gb", " ".join(titles).replace("گوشی ", ""))
        self.assertFalse(any("iphone" in t and c["kind"].startswith("خرید از تهران")
                             for t, c in zip(titles, snap["opportunities"])))


class RetentionAndSchemaTests(Base):
    def test_retention_never_below_60_days(self):
        db = self.db
        db.upsert_listing(item("a", "گوشی A"), ago(24 * 45))
        db.upsert_listing(item("b", "گوشی B"), ago(24 * 75))
        db.mark_one_missing("b", ago(24 * 74), "http_404", 404)
        db.prune(5)    # حتی با درخواست ۵ روز، حداقل ۶۰ روز نگه داشته می‌شود
        ids = {r["ad_id"] for r in db.listings()}
        self.assertIn("a", ids)
        self.assertNotIn("b", ids)
        self.assertEqual(db.config()["retention_days"], 90)
        db.record_settings({"retention_days": 10})
        self.assertEqual(db.config()["retention_days"], 60)

    def test_observation_volume_is_bounded(self):
        for h in range(0, 24, 3):
            self.db.upsert_listing(item("a", "گوشی A"), ago(24 - h))
        n = len(self.db.observations())
        self.assertLessEqual(n, 3)       # ۸ اسکن ← حداکثر چند رخداد، نه ۸ تا
        self.db.upsert_listing(item("a", "گوشی A", price=7_000_000), ago(0))
        self.assertEqual(len(self.db.observations()), n + 1)   # تغییر قیمت ثبت می‌شود

    def test_deeper_category_wins_and_published_time_estimated(self):
        self.db.upsert_listing(item("a", "سامسونگ A52", category="موبایل", depth=1, label="۵ ساعت پیش"), ago(3))
        self.db.upsert_listing(item("a", "سامسونگ A52", category="کالای دیجیتال", depth=0, label="۸ ساعت پیش"), ago(0))
        row = self.db.listings()[0]
        self.assertEqual(row["category"], "موبایل")
        self.assertTrue(row["published_at_est"].startswith((NOW - timedelta(hours=8)).strftime("%Y-%m-%dT%H")))

    def test_old_database_is_migrated(self):
        import sqlite3
        path = Path(self.tmp.name) / "old.sqlite3"
        conn = sqlite3.connect(path)
        conn.executescript("""CREATE TABLE listings(ad_id TEXT PRIMARY KEY, source_key TEXT NOT NULL, city TEXT NOT NULL,
            category TEXT NOT NULL, title TEXT NOT NULL, normalized_title TEXT NOT NULL, price_toman INTEGER,
            published_label TEXT, url TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, missing_since TEXT,
            status TEXT NOT NULL DEFAULT 'active');
            INSERT INTO listings VALUES('x','s','اردکان','موبایل','آیفون 13 128 گیگ','آیفون 13',9000000,NULL,'https://divar.ir/v/x','2026-01-01T00:00:00+00:00','2026-01-02T00:00:00+00:00',NULL,'active');""")
        conn.commit(); conn.close()
        db = Database(path)
        self.assertIn("iphone", db.listings()[0]["block_key"])


class CatalogTests(Base):
    def test_effective_sources_replace_parent_with_enabled_children(self):
        db = self.db
        cfg = Settings(Path("x"), Path(__file__).parents[1] / "sources.toml")
        before = effective_sources(db, cfg, "home")
        self.assertTrue(all(s.role == "home" for s in before))
        self.assertFalse(any("services" in s.url or "jobs" in s.url for s in before))   # غیرکالایی پیش‌فرض خارج است
        db.upsert_catalog([{"key": "ardakan-mobile", "name": "اردکان - موبایل", "city": "اردکان", "category": "موبایل",
                            "url": "https://divar.ir/s/ardakan/mobile-phones", "parent_key": "ardakan-electronic-devices"},
                           {"key": "ardakan-tv", "name": "اردکان - تلویزیون", "city": "اردکان", "category": "تلویزیون",
                            "url": "https://divar.ir/s/ardakan/tv", "parent_key": "ardakan-electronic-devices"}])
        db.set_catalog_enabled("ardakan-tv", False)
        keys = {s.key for s in effective_sources(db, cfg, "home")}
        self.assertIn("ardakan-mobile", keys)
        self.assertNotIn("ardakan-tv", keys)
        self.assertNotIn("ardakan-electronic-devices", keys)
        db.replace_targeted(targeted_rows([{"query": "samsung a52 128gb", "category": "موبایل"}]))
        tehran = effective_sources(db, cfg, "compare")
        self.assertTrue(any(s.kind == "targeted" and "q=samsung" in s.url for s in tehran))
        db.record_settings({"include_non_goods": True})
        self.assertTrue(any("services" in s.url for s in effective_sources(db, cfg, "home")))

    def test_category_link_parser_ignores_filters_and_other_cities(self):
        html = ('<a href="/s/ardakan/mobile-phones">موبایل ۲۳</a><a href="/s/ardakan/x?brand=1">فیلتر</a>'
                '<a href="/s/tehran/mobile-phones">تهران</a><a href="/v/a/b">آگهی</a>')
        links = parse_category_links(html, "https://divar.ir/s/ardakan/electronic-devices")
        self.assertEqual([l["slug"] for l in links], ["mobile-phones"])
        self.assertEqual(links[0]["label"], "موبایل")


class ExportTests(Base):
    def test_final_report_contents(self):
        self.seed_market(extra_home_active=2)
        path = export_report(self.db, Path(self.tmp.name) / "r", "monthly")
        book = load_workbook(path)
        ws = book["۳۰ فرصت برتر"]
        header = [c.value for c in ws[1]]
        for col in ("قیمت مناسب خرید (حداکثر، تومان)", "قیمت متداول اردکان (میانه)", "میانهٔ ساعت تا ناپدیدشدن", "ارزش خرید؟"):
            self.assertIn(col, header)
        row = {h: c.value for h, c in zip(header, ws[2])}
        self.assertEqual(row["ارزش خرید؟"], "ارزش خرید دارد")
        self.assertGreater(row["قیمت متداول اردکان (میانه)"], row["قیمت مناسب خرید (حداکثر، تومان)"])
        self.assertLess(row["میانهٔ ساعت تا ناپدیدشدن"], 24)
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertIn("تهران-اردکان", book.sheetnames)
        gone = book["ناپدیدشده‌ها"]
        self.assertEqual(gone.max_row - 1, 6)       # شش آگهی ناپدیدشدهٔ سناریو


if __name__ == "__main__":
    unittest.main()


class SchedulerTests(Base):
    def test_home_runs_every_interval_and_compare_slower(self):
        from unittest.mock import patch
        from divar_watch import service
        db = self.db
        db.record_settings({"home_interval_hours": 3, "compare_interval_hours": 12})
        calls = []
        now = datetime.now(UTC)
        db.mark_run("discovery", now.isoformat())
        db.mark_run("prune", now.isoformat())
        db.mark_run("report", now.isoformat())
        db.mark_run("home", (now - timedelta(hours=2)).isoformat())      # هنوز موعد نرسیده
        db.mark_run("compare", (now - timedelta(hours=5)).isoformat())    # هنوز موعد نرسیده
        with patch.object(service, "collect_all", side_effect=lambda d, scope: calls.append(scope) or {}):
            self.assertEqual(service.run_pending_tasks(db), [])
            db.mark_run("home", (now - timedelta(hours=3, minutes=1)).isoformat())
            self.assertEqual(service.run_pending_tasks(db), ["home"])
            db.mark_run("compare", (now - timedelta(hours=12, minutes=1)).isoformat())
            self.assertEqual(service.run_pending_tasks(db), ["home", "compare"])
        self.assertEqual(calls, ["home", "home", "compare"])

    def test_interval_is_limited_to_one_to_24_hours(self):
        self.db.record_settings({"home_interval_hours": 0.2})
        self.assertEqual(self.db.config()["home_interval_hours"], 1)
        self.db.record_settings({"home_interval_hours": 99})
        self.assertEqual(self.db.config()["home_interval_hours"], 24)


class WebEmptyTests(unittest.TestCase):
    def test_every_page_renders_on_empty_database(self):
        import importlib
        import os
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["DATABASE_PATH"] = str(Path(tmp) / "e.sqlite3")
            from divar_watch import web
            web = importlib.reload(web)
            client = TestClient(web.app)
            for path in ("/", "/opportunities", "/opportunities?all=1", "/listings", "/categories", "/sales",
                         "/reports", "/settings", "/health", "/api/scan-status", "/export.xlsx"):
                self.assertEqual(client.get(path).status_code, 200, path)
            os.environ.pop("DATABASE_PATH")
