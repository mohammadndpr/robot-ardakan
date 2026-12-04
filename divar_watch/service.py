from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from .catalog import discover_home_categories, effective_sources, targeted_rows
from .classify import classify_all
from .collector import CollectedSource, PoliteCollector
from .config import Settings, load_settings
from .database import Database, iso_plus, now_utc
from .market import analysis_snapshot, invalidate_cache, targeted_queries


def runtime_settings(db: Database) -> Settings:
    """تنظیمات محیطی + مقادیری که کاربر در داشبورد تغییر داده است."""
    cfg, app = load_settings(), db.config()
    return replace(cfg,
                   min_request_interval_seconds=float(app["min_request_interval_seconds"]),
                   scroll_interval_seconds=float(app["scroll_interval_seconds"]),
                   max_scrolls=int(app["max_scrolls_home"]),
                   max_scrolls_compare=int(app["max_scrolls_compare"]))


_scan_lock = threading.Lock()
_status_lock = threading.Lock()
_status: dict[str, Any] = {"state": "idle", "scope": "", "current": "", "completed": 0, "total": 0,
                           "successes": 0, "failures": 0, "items": 0, "error": "", "events": [],
                           "phase": "", "discovered": 0, "scroll": 0}


def _status_update(**values):
    with _status_lock:
        _status.update(values)


def scan_status():
    with _status_lock:
        return {**_status, "events": list(_status["events"])}


class ScanAlreadyRunning(RuntimeError):
    pass


def _execute_locked(db: Database, scope: str):
    _status_update(state="running", scope=scope, current="", completed=0, total=0, successes=0, failures=0,
                   items=0, error="", events=[], phase="", discovered=0, scroll=0)
    try:
        result = _collect_all(db, scope)
        _status_update(state="finished", current="", phase="")
        return result
    except Exception as exc:
        _status_update(state="error", current="", error=str(exc))
        raise
    finally:
        _scan_lock.release()


def collect_all(db: Database, scope: str = "all") -> dict[str, Any]:
    if not _scan_lock.acquire(blocking=False):
        raise ScanAlreadyRunning("رصد قبلاً شروع شده و هنوز در حال اجرا است")
    return _execute_locked(db, scope)


def start_background_scan(db: Database, scope: str = "all") -> bool:
    if not _scan_lock.acquire(blocking=False):
        return False

    def run():
        try:
            _execute_locked(db, scope)
        except Exception as exc:
            print(f"خطا در رصد: {exc}", flush=True)
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        _scan_lock.release()
        raise
    return True


def refresh_targeted(db: Database) -> int:
    """جستجوهای هدفمند تهران را از روی پرتقاضاترین کالاهای اردکان بازسازی می‌کند."""
    limit = int(db.config()["targeted_queries"])
    if limit <= 0:
        db.replace_targeted([])
        return 0
    rows = targeted_rows(targeted_queries(analysis_snapshot(db), limit))
    db.replace_targeted(rows)
    return len(rows)


def _collect_all(db: Database, scope: str) -> dict[str, Any]:
    cfg = runtime_settings(db)
    app = db.config()
    started = now_utc()
    if scope in ("compare", "all"):
        _status_update(phase="ساخت جستجوهای هدفمند تهران")
        try:
            refresh_targeted(db)
        except Exception as exc:  # جستجوی هدفمند اختیاری است؛ خطا نباید کل رصد را متوقف کند
            print(f"خطا در ساخت جستجوهای هدفمند: {exc}", flush=True)
    sources = effective_sources(db, cfg, scope)
    _status_update(total=len(sources), started_at=started)
    run_ids = {s.key: db.start_scan(s.key, started) for s in sources}
    collector = PoliteCollector(cfg)
    summary: dict[str, Any] = {"started_at": started, "scope": scope, "sources": [], "successes": 0,
                               "failures": 0, "missing_marked": 0, "new": 0}
    max_checks = int(app["max_checks_per_source"])

    def save_result(source, result):
        _status_update(phase="در حال ثبت و بررسی وضعیت آگهی‌ها")
        scan_id = run_ids[source.key]
        if isinstance(result, CollectedSource):
            at = now_utc()
            stats = db.upsert_many(result.listings, at)
            observed = {str(x["ad_id"]) for x in result.listings}
            missing = checked = unknown = 0
            if source.role == "home" and source.kind != "targeted":
                # ۱) فهرست کامل اسکرول شده: غیبت در دو اسکن کامل پیاپی = ناپدیدشدن
                if result.exhausted:
                    for ad_id in db.bump_absent(source.key, observed):
                        missing += int(db.mark_one_missing(ad_id, at, "absent_from_list"))
                # ۲) بررسی مستقیم صفحهٔ آگهی‌های دیده‌نشده؛ فقط ۴۰۴/۴۱۰ قطعی است
                for cand in db.check_candidates(source.key, observed, at, max_checks):
                    state, code = collector.check_listing_detail(cand["url"])
                    checked += 1
                    if state == "missing":
                        missing += int(db.mark_one_missing(cand["ad_id"], now_utc(), f"http_{code}", code))
                    elif state == "available":
                        db.record_check(cand["ad_id"], "available", code, None if result.exhausted else iso_plus(at, 12))
                    else:
                        unknown += 1
                        db.record_check(cand["ad_id"], "unknown", code, iso_plus(at, 6))
            db.finish_scan(scan_id, "success", len(result.listings))
            db.update_catalog_scan(source.key, "success", len(result.listings), None, result.exhausted)
            summary["successes"] += 1
            summary["missing_marked"] += missing
            summary["new"] += stats["new"]
            summary["sources"].append({"key": source.key, "status": "success", "items": len(result.listings),
                                       "new": stats["new"], "missing_marked": missing, "checked": checked,
                                       "unknown": unknown, "exhausted": result.exhausted})
        else:
            error = str(result or "نتیجه‌ای از مرورگر دریافت نشد")
            db.finish_scan(scan_id, "failed", error=error)
            db.update_catalog_scan(source.key, "failed", 0, error, None)
            summary["failures"] += 1
            summary["sources"].append({"key": source.key, "status": "failed", "error": error})
        event = summary["sources"][-1]
        with _status_lock:
            _status["completed"] += 1
            _status["successes"] = summary["successes"]
            _status["failures"] = summary["failures"]
            _status["items"] += event.get("items", 0)
            _status["events"].append({"name": source.name, **event})

    def start_source(source):
        _status_update(current=source.name, phase="در حال بارگذاری صفحه", discovered=0, scroll=0)

    def source_progress(source, count, step):
        _status_update(phase="در حال دریافت آگهی‌ها", discovered=count, scroll=step)

    collector.collect(sources, on_result=save_result, on_start=start_source, on_progress=source_progress)

    _status_update(phase="طبقه‌بندی آگهی‌های ناپدیدشده")
    summary["classified"] = classify_all(db)
    for task in {"home": ("home",), "compare": ("compare",), "all": ("home", "compare")}.get(scope, ()):
        db.mark_run(task, started)
    db.record_settings({f"last_duration_{scope}": round((datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds())})
    invalidate_cache()
    summary["finished_at"] = now_utc()
    return summary


def run_discovery(db: Database) -> dict[str, Any]:
    if not _scan_lock.acquire(blocking=False):
        raise ScanAlreadyRunning("رصد در حال اجرا است")
    try:
        _status_update(state="running", scope="discovery", phase="کشف دسته‌های اردکان", current="", completed=0,
                       total=0, events=[], error="")
        cfg = runtime_settings(db)
        result = discover_home_categories(db, PoliteCollector(cfg), cfg)
        _status_update(state="finished", phase="", error="؛ ".join(result["errors"])[:300])
        return result
    except Exception as exc:
        _status_update(state="error", error=str(exc))
        raise
    finally:
        _scan_lock.release()


def start_background_discovery(db: Database) -> bool:
    if _scan_lock.locked():
        return False

    def run():
        try:
            run_discovery(db)
        except Exception as exc:
            print(f"خطا در کشف دسته‌ها: {exc}", flush=True)
    threading.Thread(target=run, daemon=True).start()
    return True


def _due(db: Database, task: str, hours: float, now: datetime | None = None) -> bool:
    last = db.last_run(task)
    if not last:
        return True
    return (now or datetime.now(UTC)) - datetime.fromisoformat(last) >= timedelta(hours=hours)


def run_pending_tasks(db: Database) -> list[str]:
    """یک دور از زمان‌بند: هر کاری که موعدش رسیده اجرا می‌شود. برای تست جدا از حلقهٔ daemon است."""
    from .export import export_report
    cfg, done = db.config(), []
    if _due(db, "discovery", float(cfg["discover_every_days"]) * 24):
        try:
            print(f"کشف دسته‌ها: {json.dumps(run_discovery(db), ensure_ascii=False)}", flush=True)
        except ScanAlreadyRunning:
            return done
        db.mark_run("discovery")
        done.append("discovery")
    for scope, key in (("home", "home_interval_hours"), ("compare", "compare_interval_hours")):
        if _due(db, scope, float(cfg[key])):
            print(json.dumps(collect_all(db, scope), ensure_ascii=False), flush=True)
            done.append(scope)
    if _due(db, "prune", 24):
        print("پاک‌سازی تاریخچه:", db.prune(float(cfg["retention_days"])), flush=True)
        db.mark_run("prune")
        done.append("prune")
    if _due(db, "report", 24) and db.listings():
        if _scan_lock.acquire(blocking=False):
            try:
                _status_update(state="reporting", phase="در حال ساخت گزارش اکسل")
                print(export_report(db, db.path.parent / "reports", "daily"), flush=True)
                _status_update(state="finished", phase="", current="")
                db.mark_run("report")
                done.append("report")
            finally:
                _scan_lock.release()
    return done


def run_daemon(db: Database) -> None:
    print("رصد زمان‌بندی‌شده فعال است؛ توقف با Ctrl+C", flush=True)
    while True:
        if os.getenv("DIVAR_TRIAL") == "1":
            try:
                from .trial import trial_status
                if not trial_status()[0]:
                    return
            except Exception:
                return
        try:
            run_pending_tasks(db)
        except Exception as exc:
            _status_update(state="error", error=str(exc), current="")
            print(f"خطا: {exc}", flush=True)
        time.sleep(60)
