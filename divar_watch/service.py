from __future__ import annotations

import json
import os
import random
import time
import threading
from dataclasses import replace
from typing import Any

from .collector import CollectedSource,PoliteCollector
from .config import Settings,load_settings,load_sources
from .database import Database,now_utc


def runtime_settings(db:Database)->Settings:
    cfg=load_settings()
    try: cfg=replace(cfg,min_request_interval_seconds=max(1,float(json.loads(db.settings().get("min_request_interval_seconds","null")))))
    except (ValueError,TypeError,json.JSONDecodeError): pass
    return cfg


_scan_lock = threading.Lock()
_status_lock = threading.Lock()
_status = {"state": "idle", "current": "", "completed": 0, "total": 0,
           "successes": 0, "failures": 0, "items": 0, "error": "", "events": []}


def _status_update(**values):
    with _status_lock:
        _status.update(values)


def scan_status():
    with _status_lock:
        return {**_status, "events": list(_status["events"])}


class ScanAlreadyRunning(RuntimeError):
    pass


def _execute_locked(db):
    _status_update(state='running', current='', completed=0, total=0,
                   successes=0, failures=0, items=0, error='', events=[], phase='', discovered=0, scroll=0)
    try:
        result = _collect_all(db)
        _status_update(state='finished', current='')
        return result
    except Exception as exc:
        _status_update(state='error', current='', error=str(exc))
        raise
    finally:
        _scan_lock.release()


def collect_all(db:Database)->dict[str,Any]:
    if not _scan_lock.acquire(blocking=False):
        raise ScanAlreadyRunning('رصد قبلاً شروع شده و هنوز در حال اجرا است')
    return _execute_locked(db)


def start_background_scan(db:Database)->bool:
    if not _scan_lock.acquire(blocking=False):
        return False
    def run():
        try: _execute_locked(db)
        except Exception as exc: print(f"خطا در رصد: {exc}", flush=True)
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        _scan_lock.release()
        raise
    return True


def _collect_all(db:Database)->dict[str,Any]:
    cfg=runtime_settings(db); sources=load_sources(cfg.sources_file); started=now_utc()
    _status_update(total=len(sources), started_at=started)
    run_ids={s.key:db.start_scan(s.key,started) for s in sources}; collector=PoliteCollector(cfg)
    summary={"started_at":started,"sources":[],"successes":0,"failures":0,"missing_marked":0}
    def save_result(source, result):
        _status_update(phase='در حال ثبت و بررسی وضعیت آگهی‌ها')
        scan_id=run_ids[source.key]
        if isinstance(result,CollectedSource):
            at=now_utc()
            for item in result.listings: db.upsert_listing(item,at)
            # Absence from a bounded scroll is not evidence of deletion.
            observed={str(x['ad_id']) for x in result.listings}; missing=0; checked=0; unknown=0
            candidates=[x for x in db.listings('active') if x['source_key']==source.key and x['ad_id'] not in observed]
            for item in random.sample(candidates, min(50, len(candidates))):
                state=collector.check_listing(item['url']); checked+=1
                if state=='missing': missing+=int(db.mark_one_missing(item['ad_id']))
                elif state=='unknown': unknown+=1
            db.finish_scan(scan_id,"success",len(result.listings)); summary["successes"]+=1; summary["missing_marked"]+=missing
            summary["sources"].append({"key":source.key,"status":"success","items":len(result.listings),"missing_marked":missing,"checked":checked,"unknown":unknown,"pending":max(0,len(candidates)-checked)})
        else:
            error=str(result or "نتیجه‌ای از مرورگر دریافت نشد"); db.finish_scan(scan_id,"failed",error=error)
            summary["failures"]+=1; summary["sources"].append({"key":source.key,"status":"failed","error":error})
        event=summary["sources"][-1]
        with _status_lock:
            _status["completed"]+=1
            _status["successes"]=summary["successes"]
            _status["failures"]=summary["failures"]
            _status["items"]+=event.get("items",0)
            _status["events"].append({"name":source.name, **event})
    def start_source(source):
        _status_update(current=source.name, phase='در حال بارگذاری صفحه', discovered=0, scroll=0)
    def source_progress(source, count, step):
        _status_update(phase='در حال دریافت آگهی‌ها', discovered=count, scroll=step)
    collector.collect(sources,on_result=save_result,on_start=start_source,on_progress=source_progress)
    summary["finished_at"]=now_utc(); return summary


def run_daemon(db:Database)->None:
    from .export import export_xlsx
    due=0.0; print("رصد زمان‌بندی‌شده فعال است؛ توقف با Ctrl+C",flush=True)
    while True:
        if time.monotonic()>=due:
            if os.getenv("DIVAR_TRIAL") == "1":
                try:
                    from .trial import trial_status
                    if not trial_status()[0]: return
                except Exception:
                    return
            try:
                print(json.dumps(collect_all(db),ensure_ascii=False),flush=True)
                if _scan_lock.acquire(blocking=False):
                    try:
                        _status_update(state='reporting', phase='در حال ساخت گزارش‌ها')
                        for period in ("daily","weekly","monthly"):
                            _status_update(current=period)
                            print(export_xlsx(db,db.path.parent/"reports",period),flush=True)
                        _status_update(state='finished',current='',phase='')
                    finally:
                        _scan_lock.release()
            except Exception as exc:
                _status_update(state='error',error=str(exc),current='')
                print(f"خطا: {exc}",flush=True)
            try: hours=float(json.loads(db.settings().get("scan_interval_hours","24")))
            except (ValueError,TypeError,json.JSONDecodeError): hours=24
            due=time.monotonic()+min(744,max(1,hours))*3600
        time.sleep(min(60,max(1,due-time.monotonic())))
