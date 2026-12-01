from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable


def now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS listings(
                  ad_id TEXT PRIMARY KEY, source_key TEXT NOT NULL, city TEXT NOT NULL,
                  category TEXT NOT NULL, title TEXT NOT NULL, normalized_title TEXT NOT NULL,
                  price_toman INTEGER, published_label TEXT, url TEXT NOT NULL,
                  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, missing_since TEXT,
                  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','missing'))
                );
                CREATE INDEX IF NOT EXISTS idx_listings_scope ON listings(city,category,status);
                CREATE TABLE IF NOT EXISTS observations(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ad_id TEXT NOT NULL REFERENCES listings(ad_id),
                  source_key TEXT NOT NULL, observed_at TEXT NOT NULL, listed INTEGER NOT NULL,
                  price_toman INTEGER, title TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_observations_time ON observations(observed_at);
                CREATE TABLE IF NOT EXISTS scan_runs(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, source_key TEXT NOT NULL,
                  started_at TEXT NOT NULL, completed_at TEXT, status TEXT NOT NULL,
                  item_count INTEGER NOT NULL DEFAULT 0, error TEXT
                );
                CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            """)

    def start_scan(self, source_key: str, started_at: str | None = None) -> int:
        with self.connection() as conn:
            cur = conn.execute("INSERT INTO scan_runs(source_key,started_at,status) VALUES(?,?,'running')",
                               (source_key, started_at or now_utc()))
            return int(cur.lastrowid)

    def upsert_listing(self, item: dict[str, Any], observed_at: str | None = None) -> None:
        at = observed_at or now_utc()
        with self.connection() as conn:
            conn.execute("""INSERT INTO listings(ad_id,source_key,city,category,title,normalized_title,price_toman,
                published_label,url,first_seen,last_seen,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,'active')
                ON CONFLICT(ad_id) DO UPDATE SET source_key=excluded.source_key,city=excluded.city,
                category=excluded.category,title=excluded.title,normalized_title=excluded.normalized_title,
                price_toman=excluded.price_toman,published_label=COALESCE(excluded.published_label,listings.published_label),
                url=excluded.url,last_seen=excluded.last_seen,missing_since=NULL,status='active'""",
                (item["ad_id"],item["source_key"],item["city"],item["category"],item["title"],
                 item["normalized_title"],item.get("price_toman"),item.get("published_label"),item["url"],at,at))
            conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) VALUES(?,?,?,1,?,?)",
                         (item["ad_id"],item["source_key"],at,item.get("price_toman"),item["title"]))

    def mark_missing(self, source_key: str, observed_ids: Iterable[str], when: str | None = None) -> int:
        observed, at, changed = set(observed_ids), when or now_utc(), 0
        with self.connection() as conn:
            rows = conn.execute("SELECT ad_id FROM listings WHERE source_key=? AND status='active'", (source_key,)).fetchall()
            for row in rows:
                ad_id = row["ad_id"]
                if ad_id in observed:
                    continue
                conn.execute("UPDATE listings SET status='missing',missing_since=? WHERE ad_id=?", (at,ad_id))
                conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) "
                             "SELECT ad_id,source_key,?,0,price_toman,title FROM listings WHERE ad_id=?", (at,ad_id))
                changed += 1
        return changed

    def mark_one_missing(self, ad_id: str, when: str | None = None) -> bool:
        at = when or now_utc()
        with self.connection() as conn:
            cur = conn.execute("UPDATE listings SET status='missing',missing_since=? WHERE ad_id=? AND status='active'", (at, ad_id))
            if cur.rowcount:
                conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) SELECT ad_id,source_key,?,0,price_toman,title FROM listings WHERE ad_id=?", (at, ad_id))
            return bool(cur.rowcount)

    def finish_scan(self, scan_id: int, status: str, item_count: int = 0, error: str | None = None) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE scan_runs SET completed_at=?,status=?,item_count=?,error=? WHERE id=?",
                         (now_utc(),status,item_count,error[:1000] if error else None,scan_id))

    def listings(self, status: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM listings", ()
        if status:
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY last_seen DESC"
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(sql,params)]

    def observations(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM observations ORDER BY observed_at")]

    def scan_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT ?",(limit,))]

    def settings(self) -> dict[str, str]:
        with self.connection() as conn:
            return {row["key"]:row["value"] for row in conn.execute("SELECT key,value FROM app_settings")}

    def record_settings(self, values: dict[str, Any]) -> None:
        with self.connection() as conn:
            conn.executemany("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             [(k,json.dumps(v,ensure_ascii=False)) for k,v in values.items()])
