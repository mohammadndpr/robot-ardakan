from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .config import load_app_config
from .text import parse_relative_offset_hours, product_signature


def now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def iso_plus(base: str | None, hours: float) -> str:
    start = datetime.fromisoformat(base) if base else datetime.now(UTC)
    return (start + timedelta(hours=hours)).replace(microsecond=0).isoformat()


# ستون‌هایی که پس از نسخهٔ اول اضافه شده‌اند؛ برای پایگاه‌های قدیمی خودکار migrate می‌شوند.
LISTING_EXTRA_COLUMNS = {
    "block_key": "TEXT", "clean_title": "TEXT", "cat_depth": "INTEGER NOT NULL DEFAULT 0",
    "published_at_est": "TEXT", "vanished_at_est": "TEXT", "miss_count": "INTEGER NOT NULL DEFAULT 0",
    "outcome": "TEXT", "outcome_score": "INTEGER", "outcome_reasons": "TEXT",
    "outcome_final": "INTEGER NOT NULL DEFAULT 0", "manual_outcome": "TEXT", "repost_of": "TEXT",
    "next_check_at": "TEXT", "last_check_result": "TEXT", "last_http_status": "INTEGER",
    "last_obs_at": "TEXT", "price_first": "INTEGER", "missing_reason": "TEXT",
}

OUTCOMES = ("sold_likely", "uncertain", "deleted", "expired", "reposted")
EFFECTIVE_OUTCOME_SQL = ("COALESCE(CASE manual_outcome WHEN 'sold' THEN 'sold_likely' "
                         "WHEN 'not_sold' THEN 'deleted' END, outcome)")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    # ------------------------------------------------------------------ اتصال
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
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ad_id TEXT NOT NULL REFERENCES listings(ad_id) ON DELETE CASCADE,
                  source_key TEXT NOT NULL, observed_at TEXT NOT NULL, listed INTEGER NOT NULL,
                  price_toman INTEGER, title TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_observations_time ON observations(observed_at);
                CREATE INDEX IF NOT EXISTS idx_observations_ad ON observations(ad_id);
                CREATE TABLE IF NOT EXISTS scan_runs(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, source_key TEXT NOT NULL,
                  started_at TEXT NOT NULL, completed_at TEXT, status TEXT NOT NULL,
                  item_count INTEGER NOT NULL DEFAULT 0, error TEXT
                );
                CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS catalog(
                  key TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, category TEXT NOT NULL,
                  url TEXT NOT NULL, parent_key TEXT, depth INTEGER NOT NULL DEFAULT 0,
                  kind TEXT NOT NULL DEFAULT 'sub', enabled INTEGER NOT NULL DEFAULT 1, query TEXT,
                  last_scan_at TEXT, last_status TEXT, last_count INTEGER, last_error TEXT,
                  last_exhausted INTEGER
                );
            """)
            have = {row["name"] for row in conn.execute("PRAGMA table_info(listings)")}
            for column, ddl in LISTING_EXTRA_COLUMNS.items():
                if column not in have:
                    conn.execute(f"ALTER TABLE listings ADD COLUMN {column} {ddl}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_block ON listings(block_key,city)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_outcome ON listings(outcome,city)")
            # پایگاه‌های قدیمی: ستون‌های جدید را برای ردیف‌های موجود پر کن
            rows = conn.execute("SELECT ad_id,title,category FROM listings WHERE block_key IS NULL").fetchall()
            for row in rows:
                sig = product_signature(row["title"], row["category"])
                conn.execute("UPDATE listings SET block_key=?,clean_title=?,price_first=price_toman WHERE ad_id=?",
                             (sig["block_key"], sig["clean_title"], row["ad_id"]))

    # --------------------------------------------------------------- تنظیمات
    def settings(self) -> dict[str, str]:
        with self.connection() as conn:
            return {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM app_settings")}

    def record_settings(self, values: dict[str, Any]) -> None:
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])

    def config(self) -> dict[str, object]:
        return load_app_config(self.settings())

    def last_run(self, task: str) -> str | None:
        raw = self.settings().get(f"last_run_{task}")
        return json.loads(raw) if raw else None

    def mark_run(self, task: str, when: str | None = None) -> None:
        self.record_settings({f"last_run_{task}": when or now_utc()})

    # ---------------------------------------------------------------- اسکن‌ها
    def start_scan(self, source_key: str, started_at: str | None = None) -> int:
        with self.connection() as conn:
            cur = conn.execute("INSERT INTO scan_runs(source_key,started_at,status) VALUES(?,?,'running')",
                               (source_key, started_at or now_utc()))
            return int(cur.lastrowid)

    def finish_scan(self, scan_id: int, status: str, item_count: int = 0, error: str | None = None) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE scan_runs SET completed_at=?,status=?,item_count=?,error=? WHERE id=?",
                         (now_utc(), status, item_count, error[:1000] if error else None, scan_id))

    def scan_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM scan_runs ORDER BY started_at DESC,id DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------- ثبت آگهی‌ها
    def upsert_listing(self, item: dict[str, Any], observed_at: str | None = None) -> None:
        self.upsert_many([item], observed_at)

    def upsert_many(self, items: Iterable[dict[str, Any]], observed_at: str | None = None) -> dict[str, int]:
        """همهٔ آگهی‌های یک منبع را در یک تراکنش ثبت می‌کند.

        برای کم‌ماندن حجم تاریخچه، رخداد (observation) فقط هنگام آگهی جدید، تغییر قیمت،
        بازگشت پس از ناپدیدشدن، یا پس از ۲۰ ساعت از آخرین رخداد ثبت می‌شود.
        """
        at = observed_at or now_utc()
        stats = {"new": 0, "updated": 0, "reappeared": 0}
        with self.connection() as conn:
            for item in items:
                depth = int(item.get("cat_depth", item.get("depth", 0)) or 0)
                old = conn.execute("SELECT price_toman,status,last_obs_at,cat_depth,category,source_key FROM listings WHERE ad_id=?",
                                   (item["ad_id"],)).fetchone()
                price = item.get("price_toman")
                if old is None:
                    sig = product_signature(item["title"], item["category"])
                    offset = parse_relative_offset_hours(item.get("published_label"))
                    published = iso_plus(at, -offset) if offset is not None else None
                    conn.execute("""INSERT INTO listings(ad_id,source_key,city,category,title,normalized_title,price_toman,
                        published_label,url,first_seen,last_seen,status,block_key,clean_title,cat_depth,published_at_est,
                        last_obs_at,price_first,miss_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?,0)""",
                        (item["ad_id"], item["source_key"], item["city"], item["category"], item["title"],
                         item["normalized_title"], price, item.get("published_label"), item["url"], at, at,
                         item.get("block_key") or sig["block_key"], item.get("clean_title") or sig["clean_title"],
                         depth, published, at, price))
                    conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) VALUES(?,?,?,1,?,?)",
                                 (item["ad_id"], item["source_key"], at, price, item["title"]))
                    stats["new"] += 1
                    continue
                reappeared = old["status"] == "missing"
                # دستهٔ دقیق‌تر (عمق بیشتر) بر دستهٔ کلی‌تر ترجیح داده می‌شود تا آگهی بین والد و فرزند جابه‌جا نشود
                keep_category = depth < int(old["cat_depth"] or 0)
                category = old["category"] if keep_category else item["category"]
                source_key = old["source_key"] if keep_category else item["source_key"]
                depth_final = max(depth, int(old["cat_depth"] or 0))
                sig = product_signature(item["title"], category)
                flag = int(reappeared)
                conn.execute("""UPDATE listings SET source_key=?,city=?,category=?,title=?,normalized_title=?,price_toman=?,
                    published_label=COALESCE(published_label,?),url=?,last_seen=?,missing_since=NULL,vanished_at_est=NULL,
                    status='active',miss_count=0,block_key=?,clean_title=?,cat_depth=?,
                    outcome=CASE WHEN ?=1 THEN NULL ELSE outcome END,
                    outcome_score=CASE WHEN ?=1 THEN NULL ELSE outcome_score END,
                    outcome_reasons=CASE WHEN ?=1 THEN NULL ELSE outcome_reasons END,
                    outcome_final=CASE WHEN ?=1 THEN 0 ELSE outcome_final END,
                    missing_reason=CASE WHEN ?=1 THEN NULL ELSE missing_reason END,
                    price_first=COALESCE(price_first,?) WHERE ad_id=?""",
                    (source_key, item["city"], category, item["title"], item["normalized_title"], price,
                     item.get("published_label"), item["url"], at, item.get("block_key") or sig["block_key"],
                     item.get("clean_title") or sig["clean_title"], depth_final,
                     flag, flag, flag, flag, flag, price, item["ad_id"]))
                due = (old["last_obs_at"] is None or old["last_obs_at"] < iso_plus(at, -20)
                       or old["price_toman"] != price or reappeared)
                if due:
                    conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) VALUES(?,?,?,1,?,?)",
                                 (item["ad_id"], source_key, at, price, item["title"]))
                    conn.execute("UPDATE listings SET last_obs_at=? WHERE ad_id=?", (at, item["ad_id"]))
                stats["reappeared" if reappeared else "updated"] += 1
        return stats

    # ---------------------------------------------------------- ناپدیدشدن آگهی
    def mark_one_missing(self, ad_id: str, when: str | None = None, reason: str = "http_gone",
                         http_status: int | None = None) -> bool:
        at = when or now_utc()
        with self.connection() as conn:
            row = conn.execute("SELECT last_seen FROM listings WHERE ad_id=? AND status='active'", (ad_id,)).fetchone()
            if not row:
                return False
            # لحظهٔ واقعی حذف بین آخرین مشاهده و لحظهٔ تشخیص است؛ وسط بازه برآورد می‌شود
            last, detected = datetime.fromisoformat(row["last_seen"]), datetime.fromisoformat(at)
            vanished = (last + (detected - last) / 2).replace(microsecond=0).isoformat() if detected > last else at
            conn.execute("""UPDATE listings SET status='missing',missing_since=?,vanished_at_est=?,missing_reason=?,
                            last_http_status=COALESCE(?,last_http_status),outcome=NULL,outcome_final=0 WHERE ad_id=?""",
                         (at, vanished, reason, http_status, ad_id))
            conn.execute("INSERT INTO observations(ad_id,source_key,observed_at,listed,price_toman,title) "
                         "SELECT ad_id,source_key,?,0,price_toman,title FROM listings WHERE ad_id=?", (at, ad_id))
            return True

    def mark_missing(self, source_key: str, observed_ids: Iterable[str], when: str | None = None) -> int:
        """هر آگهی فعال منبع که در observed_ids نیست ناپدیدشده ثبت می‌شود."""
        observed, at, changed = set(observed_ids), when or now_utc(), 0
        with self.connection() as conn:
            ids = [r["ad_id"] for r in conn.execute("SELECT ad_id FROM listings WHERE source_key=? AND status='active'", (source_key,))]
        for ad_id in ids:
            if ad_id not in observed:
                changed += int(self.mark_one_missing(ad_id, at, "absent_from_list"))
        return changed

    def bump_absent(self, source_key: str, observed_ids: Iterable[str], threshold: int = 2) -> list[str]:
        """پس از اسکن *کامل* منبع (فهرست تمام شد): آگهی‌های غایب یک واحد شمارش می‌گیرند.
        رسیدن به آستانه (دو اسکن کامل پیاپی) یعنی ناپدیدشدن واقعی از فهرست."""
        observed = set(observed_ids)
        gone: list[str] = []
        with self.connection() as conn:
            rows = conn.execute("SELECT ad_id,miss_count FROM listings WHERE source_key=? AND status='active'", (source_key,)).fetchall()
            for row in rows:
                if row["ad_id"] in observed:
                    continue
                count = int(row["miss_count"] or 0) + 1
                conn.execute("UPDATE listings SET miss_count=? WHERE ad_id=?", (count, row["ad_id"]))
                if count >= threshold:
                    gone.append(row["ad_id"])
        return gone

    def check_candidates(self, source_key: str, observed_ids: Iterable[str], at: str, limit: int) -> list[dict[str, Any]]:
        """آگهی‌های فعالِ دیده‌نشده در این اسکن که زمان بررسی مجدد آن‌ها رسیده است (قدیمی‌ترین مشاهده اول)."""
        observed = set(observed_ids)
        with self.connection() as conn:
            rows = conn.execute("""SELECT ad_id,url FROM listings WHERE source_key=? AND status='active'
                AND (next_check_at IS NULL OR next_check_at<=?) ORDER BY last_seen ASC""", (source_key, at)).fetchall()
        return [dict(r) for r in rows if r["ad_id"] not in observed][:max(0, limit)]

    def record_check(self, ad_id: str, result: str, status: int | None, next_check_at: str | None) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE listings SET last_check_result=?,last_http_status=?,next_check_at=? WHERE ad_id=?",
                         (result, status, next_check_at, ad_id))

    # ------------------------------------------------------------ نتیجهٔ طبقه‌بندی
    def save_outcomes(self, rows: list[dict[str, Any]]) -> None:
        with self.connection() as conn:
            conn.executemany("""UPDATE listings SET outcome=?,outcome_score=?,outcome_reasons=?,outcome_final=?,repost_of=?
                                WHERE ad_id=?""",
                             [(r["outcome"], r["score"], json.dumps(r["reasons"], ensure_ascii=False),
                               int(r["final"]), r.get("repost_of"), r["ad_id"]) for r in rows])

    def set_manual_outcome(self, ad_id: str, value: str | None) -> None:
        if value not in (None, "sold", "not_sold"):
            raise ValueError("برچسب نامعتبر")
        with self.connection() as conn:
            conn.execute("UPDATE listings SET manual_outcome=? WHERE ad_id=?", (value, ad_id))

    # ----------------------------------------------------------------- خواندن
    def listings(self, status: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM listings", ()
        if status:
            sql += " WHERE status=?"
            params = (status,)
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY last_seen DESC", params)]

    def search_listings(self, *, city: str = "", category: str = "", status: str = "", outcome: str = "",
                        min_price: int | None = None, max_price: int | None = None, query: str = "",
                        max_hours: float | None = None, sort: str = "last_seen", limit: int = 50,
                        offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = ["1=1"]
        params: list[Any] = []
        for column, value in (("city", city), ("category", category), ("status", status)):
            if value:
                where.append(f"{column}=?")
                params.append(value)
        if outcome:
            where.append(f"{EFFECTIVE_OUTCOME_SQL}=?")
            params.append(outcome)
        if min_price is not None:
            where.append("price_toman>=?")
            params.append(min_price)
        if max_price is not None:
            where.append("price_toman<=?")
            params.append(max_price)
        if query:
            where.append("(title LIKE ? OR clean_title LIKE ?)")
            params += [f"%{query}%", f"%{query}%"]
        if max_hours is not None:
            where.append("status='missing' AND (julianday(COALESCE(vanished_at_est,missing_since))"
                         "-julianday(COALESCE(published_at_est,first_seen)))*24<=?")
            params.append(max_hours)
        order = {"price": "price_toman DESC", "price_asc": "price_toman ASC", "first_seen": "first_seen DESC",
                 "score": "outcome_score DESC"}.get(sort, "last_seen DESC")
        clause = " AND ".join(where)
        with self.connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM listings WHERE {clause}", params).fetchone()[0]
            rows = conn.execute(f"SELECT * FROM listings WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                                params + [limit, offset]).fetchall()
        return [dict(r) for r in rows], int(total)

    def observations(self, since: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM observations", ()
        if since:
            sql += " WHERE observed_at>=?"
            params = (since,)
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY observed_at", params)]

    def price_history(self, ad_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT observed_at,listed,price_toman FROM observations WHERE ad_id=? ORDER BY observed_at", (ad_id,))]

    # ---------------------------------------------------------------- کاتالوگ
    def upsert_catalog(self, rows: list[dict[str, Any]]) -> int:
        """دسته‌های کشف‌شده را ثبت می‌کند؛ وضعیت فعال/غیرفعال دسته‌های موجود حفظ می‌شود."""
        added = 0
        with self.connection() as conn:
            for r in rows:
                exists = conn.execute("SELECT 1 FROM catalog WHERE key=?", (r["key"],)).fetchone()
                if exists:
                    conn.execute("UPDATE catalog SET name=?,city=?,category=?,url=?,parent_key=?,depth=?,kind=?,query=? WHERE key=?",
                                 (r["name"], r["city"], r["category"], r["url"], r.get("parent_key"),
                                  r.get("depth", 1), r.get("kind", "sub"), r.get("query"), r["key"]))
                else:
                    conn.execute("""INSERT INTO catalog(key,name,city,category,url,parent_key,depth,kind,enabled,query)
                                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                 (r["key"], r["name"], r["city"], r["category"], r["url"], r.get("parent_key"),
                                  r.get("depth", 1), r.get("kind", "sub"), int(r.get("enabled", 1)), r.get("query")))
                    added += 1
        return added

    def catalog(self, kind: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM catalog", ()
        if kind:
            sql += " WHERE kind=?"
            params = (kind,)
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY city,parent_key,name", params)]

    def set_catalog_enabled(self, key: str, enabled: bool) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE catalog SET enabled=? WHERE key=?", (int(enabled), key))

    def replace_targeted(self, rows: list[dict[str, Any]]) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM catalog WHERE kind='targeted'")
        self.upsert_catalog(rows)

    def update_catalog_scan(self, key: str, status: str, count: int, error: str | None, exhausted: bool | None) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE catalog SET last_scan_at=?,last_status=?,last_count=?,last_error=?,last_exhausted=? WHERE key=?",
                         (now_utc(), status, count, (error or "")[:500] or None,
                          None if exhausted is None else int(exhausted), key))

    # ------------------------------------------------------- نگهداری تاریخچه
    def prune(self, retention_days: float) -> dict[str, int]:
        """داده‌های قدیمی‌تر از دورهٔ نگهداری را حذف می‌کند. حداقل دوره ۶۰ روز است."""
        cutoff = iso_plus(None, -24 * max(60.0, float(retention_days)))
        with self.connection() as conn:
            obs = conn.execute("DELETE FROM observations WHERE observed_at<?", (cutoff,)).rowcount
            gone = conn.execute("""DELETE FROM listings WHERE (status='missing' AND missing_since<?)
                                   OR (status='active' AND last_seen<?)""", (cutoff, cutoff)).rowcount
            runs = conn.execute("DELETE FROM scan_runs WHERE started_at<?", (cutoff,)).rowcount
        return {"observations": obs, "listings": gone, "scan_runs": runs}

    def storage_stats(self) -> dict[str, Any]:
        with self.connection() as conn:
            first = conn.execute("SELECT MIN(first_seen) FROM listings").fetchone()[0]
            counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("listings", "observations", "scan_runs")}
        size = self.path.stat().st_size if self.path.exists() else 0
        span = (datetime.now(UTC) - datetime.fromisoformat(first)).total_seconds() / 86400 if first else 0
        return {**counts, "first_seen": first, "history_days": round(span, 1), "size_mb": round(size / 1_048_576, 2)}
