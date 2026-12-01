from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

from divar_watch.analytics import analysis_snapshot
from divar_watch.collector import parse_listing_cards
from divar_watch.config import Source, load_sources
from divar_watch.database import Database
from divar_watch.export import export_xlsx
from divar_watch.text import normalize_text, parse_price_toman, parse_relative_publish_label


class CoreTests(unittest.TestCase):
    def test_persian_normalization_price_and_time(self):
        self.assertEqual(normalize_text("كالا‌ی تست يک"), "کالا ی تست یک")
        self.assertEqual(parse_price_toman("آیفون ۱۳ ۲۵,۵۰۰,۰۰۰ تومان"), 25_500_000)
        self.assertIsNone(parse_price_toman("قیمت توافقی"))
        self.assertEqual(parse_relative_publish_label("۲ ساعت پیش"), "2 ساعت پیش")

    def test_card_parser(self):
        source=Source("mobile","موبایل اردکان","اردکان","موبایل","https://divar.ir/s/ardakan/mobile-phones")
        html='<a href="/v/item/ad1"><h2>گوشی آزمایشی</h2><span>۲,۰۰۰,۰۰۰ تومان</span></a>'
        result=parse_listing_cards(html,source)
        self.assertEqual(len(result),1); self.assertEqual(result[0]["ad_id"],"ad1")
        self.assertEqual(result[0]["price_toman"],2_000_000)

    def test_sources_are_unique_and_include_both_cities(self):
        sources=load_sources(Path(__file__).parents[1]/"sources.toml")
        self.assertEqual(len({s.key for s in sources}),len(sources))
        self.assertTrue({"اردکان","تهران"}.issubset({s.city for s in sources}))

    def test_history_reappearance_analysis_and_export(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Database(Path(folder)/"test.sqlite3")
            now=datetime.now(UTC).replace(microsecond=0); earlier=(now-timedelta(hours=20)).isoformat()
            def item(ad_id,title,city,source,price):
                return {"ad_id":ad_id,"source_key":source,"city":city,"category":"موبایل","title":title,
                        "normalized_title":normalize_text(title),"price_toman":price,"published_label":None,
                        "url":f"https://divar.ir/v/{ad_id}"}
            db.upsert_listing(item("old","سامسونگ A52","اردکان","ardakan-mobile",7_000_000),earlier)
            db.mark_missing("ardakan-mobile",[],now.isoformat())
            db.upsert_listing(item("local","سامسونگ A52 128GB","اردکان","ardakan-mobile",8_000_000),now.isoformat())
            db.upsert_listing(item("tehran","سامسونگ A52 128GB","تهران","tehran-mobile",6_000_000),now.isoformat())
            snap=analysis_snapshot(db)
            self.assertEqual(snap["active_count"],2); self.assertEqual(snap["missing_count"],1)
            self.assertTrue(any(x["ad_id"]=="local" for x in snap["fast_potential"]))
            self.assertTrue(any(x["ad_id"]=="tehran" for x in snap["opportunities"]))
            report=export_xlsx(db,Path(folder)/"reports")
            book=load_workbook(report,read_only=True)
            self.assertIn("خلاصه دسته‌ها",book.sheetnames); self.assertIn("موبایل",book.sheetnames)
            book.close()


if __name__=="__main__": unittest.main()
