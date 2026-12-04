import tempfile
import unittest
from pathlib import Path

from divar_watch.catalog import city_choices, effective_sources, selected_cities
from divar_watch.config import Settings, ROOT
from divar_watch.database import Database
from divar_watch.market import analysis_snapshot
from divar_watch.database import now_utc


class CityTests(unittest.TestCase):
    def test_selection_sources_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / 'test.sqlite')
            cfg = Settings(database_path=Path(tmp) / 'test.sqlite', sources_file=ROOT / 'sources.toml')
            self.assertEqual(len(city_choices()), 1177)
            db.record_settings({'extra_city_ids': [16, 3, 1, 999999]})
            self.assertEqual({c['name'] for c in selected_cities(db)}, {'یزد', 'مشهد'})
            sources = effective_sources(db, cfg, 'compare')
            self.assertTrue(any(s.url == 'https://divar.ir/s/yazd/electronic-devices' and s.city == 'یزد' for s in sources))
            self.assertTrue(any(s.url == 'https://divar.ir/s/mashhad/electronic-devices' for s in sources))
            db.upsert_listing({'ad_id': 'yazd-test', 'source_key': 'yazd-electronic-devices', 'city': 'یزد', 'category': 'موبایل', 'title': 'آیفون', 'normalized_title': 'آیفون', 'url': 'https://divar.ir/v/a/yazd-test'}, now_utc())
            snap = analysis_snapshot(db)
            self.assertEqual(snap['compare_active'], 0)
            self.assertEqual(len(snap['listings']), 1)
            db.record_settings({'extra_city_ids': []})
            self.assertFalse(any(s.city == 'یزد' for s in effective_sources(db, cfg, 'compare')))
            self.assertEqual(len(db.listings()), 1)
