from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from openpyxl import load_workbook

from divar_watch.collector import PoliteCollector, parse_listing_cards
from divar_watch.config import Source, Settings, load_sources
from divar_watch.database import Database
from divar_watch.export import export_xlsx
from divar_watch.text import normalize_text, parse_price_toman, parse_relative_publish_label


class CoreTests(unittest.TestCase):
    def test_listing_status_conservative(self):
        cfg=Settings(Path('/tmp/test.sqlite'),Path('/tmp/sources'),min_request_interval_seconds=0,respect_robots=False)
        collector=PoliteCollector(cfg)
        for code, expected in [(200,'available'),(404,'missing'),(410,'missing'),(302,'unknown'),(403,'unknown'),(500,'unknown')]:
            with self.subTest(code=code), patch.object(collector._http,'get',return_value=SimpleNamespace(status_code=code)):
                self.assertEqual(collector.check_listing('https://divar.ir/v/test/123'),expected)
        self.assertEqual(collector.check_listing('https://example.com/v/test'), 'unknown')

    def test_mark_single_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Database(Path(folder)/'test.sqlite')
            item={'ad_id':'one','source_key':'s','city':'اردکان','category':'c','title':'t','normalized_title':'t','url':'https://divar.ir/v/t/one'}
            db.upsert_listing(item)
            self.assertTrue(db.mark_one_missing('one'))
            self.assertFalse(db.mark_one_missing('one'))
            self.assertEqual(db.listings()[0]['status'],'missing')
            self.assertEqual(len(db.observations()),2)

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

    def test_export_report_has_expected_sheets(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Database(Path(folder)/"test.sqlite3")
            now=datetime.now(UTC).replace(microsecond=0)
            for i,price in enumerate((8_000_000,8_200_000,7_900_000)):
                db.upsert_listing({"ad_id":f"a{i}","source_key":"ardakan-mobile","city":"اردکان","category":"موبایل",
                    "title":"سامسونگ A52 128 گیگ","normalized_title":normalize_text("سامسونگ A52 128 گیگ"),
                    "price_toman":price,"published_label":None,"url":f"https://divar.ir/v/a{i}"},now.isoformat())
            report=export_xlsx(db,Path(folder)/"reports")
            book=load_workbook(report,read_only=True)
            for name in ("خلاصه و راهنما","۳۰ فرصت برتر","همهٔ کالاها","ناپدیدشده‌ها","خلاصه دسته‌ها"):
                self.assertIn(name,book.sheetnames)
            book.close()


if __name__=="__main__": unittest.main()

class ScanCoordinationTests(unittest.TestCase):
    def test_scans_cannot_overlap(self):
        from divar_watch import service
        self.assertTrue(service._scan_lock.acquire(blocking=False))
        try:
            with self.assertRaises(service.ScanAlreadyRunning):
                service.collect_all(None)
        finally:
            service._scan_lock.release()

    def test_incremental_save(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from divar_watch import service
        from divar_watch.collector import CollectedSource
        with tempfile.TemporaryDirectory() as folder:
            db=Database(Path(folder)/'test.sqlite3')
            sources=[Source('a','A','اردکان','cat','https://divar.ir/s/a'), Source('b','B','اردکان','cat','https://divar.ir/s/b')]
            item={'ad_id':'one','source_key':'a','city':'اردکان','category':'cat','title':'test','normalized_title':'test','url':'https://divar.ir/v/t/one'}
            class FakeCollector:
                def __init__(self, cfg): pass
                def collect(self, sources, on_result, on_start, on_progress):
                    on_start(sources[0])
                    on_progress(sources[0],1,0)
                    on_result(sources[0], CollectedSource([item]))
                    self_check=db.listings()
                    assert len(self_check)==1 and self_check[0]['ad_id']=='one'
                    on_start(sources[1])
                    on_result(sources[1], RuntimeError('unavailable'))
                def check_listing_detail(self, url): return ('unknown', None)
            with patch.object(service,'effective_sources',return_value=sources), patch.object(service,'PoliteCollector',FakeCollector):
                result=service.collect_all(db)
            self.assertEqual((result['successes'],result['failures']),(1,1))
            self.assertEqual(len(db.listings()),1)
            status=service.scan_status()
            self.assertEqual(status['state'],'finished')
            self.assertEqual((status['completed'],status['items'],status['failures']),(2,1,1))
            self.assertEqual(status['events'][1]['error'],'unavailable')
