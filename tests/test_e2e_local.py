"""تست سرتاسری با Chromium واقعی روی یک سرور محلی (بدون اتصال به دیوار)."""
from __future__ import annotations

import http.server
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from divar_watch import service
from divar_watch.config import Settings, Source
from divar_watch.database import Database

PAGES: dict[str, list[tuple[str, str, str]]] = {}   # مسیر -> [(id, عنوان, قیمت)]


def html_for(path: str) -> str:
    cards = "".join(f'<a href="/v/x/{i}"><h2>{t}</h2><span>{p} تومان</span></a>' for i, t, p in PAGES.get(path, []))
    return f"<html><body>{cards}<div style='height:3000px'></div></body></html>"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = html_for(self.path.split("?")[0]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


@unittest.skipUnless(browser_available(), "Chromium در دسترس نیست")
class EndToEnd(unittest.TestCase):
    def test_scan_exhaustion_missing_and_classification(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "e2e.sqlite3")
            cfg = Settings(Path(tmp) / "d.sqlite3", Path("x"), min_request_interval_seconds=0, respect_robots=False,
                           max_scrolls=6, max_scrolls_compare=3, scroll_interval_seconds=0)
            source = Source("ardakan-test", "اردکان - تست", "اردکان", "موبایل", base + "/home", "sub", "", 1)
            PAGES["/home"] = [("a", "سامسونگ A52 128 گیگ", "۸,۰۰۰,۰۰۰"), ("b", "آیفون 13 128 گیگ", "۳۰,۰۰۰,۰۰۰"),
                              ("c", "شیائومی نوت 11", "۷,۰۰۰,۰۰۰")]
            with patch.object(service, "effective_sources", return_value=[source]), \
                 patch.object(service, "runtime_settings", return_value=cfg), \
                 patch.object(service, "refresh_targeted", return_value=0):
                first = service.collect_all(db, "home")
                self.assertEqual(first["sources"][0]["exhausted"], True)       # فهرست تا انتها اسکرول شد
                self.assertEqual(len(db.listings("active")), 3)
                PAGES["/home"] = PAGES["/home"][1:]                              # آگهی a ناپدید می‌شود
                service.collect_all(db, "home")
                self.assertEqual(db.listings("missing"), [])                     # یک غیبت کافی نیست
                service.collect_all(db, "home")                                  # غیبت دوم در اسکن کامل
                gone = db.listings("missing")
                self.assertEqual([r["ad_id"] for r in gone], ["a"])
                self.assertEqual(gone[0]["missing_reason"], "absent_from_list")
                self.assertIsNotNone(gone[0]["outcome"])                         # طبقه‌بندی اجرا شده
                self.assertEqual(len(db.listings("active")), 2)
        server.shutdown()


if __name__ == "__main__":
    unittest.main()
