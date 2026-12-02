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


class ScanAlreadyRunning(RuntimeError):
    pass


def collect_all(db:Database)->dict[str,Any]:
    if not _scan_lock.acquire(blocking=False):
        raise ScanAlreadyRunning('رصد قبلاً شروع شده و هنوز در حال اجرا است')
    try:
        return _collect_all(db)
    finally:
        _scan_lock.release()


def _collect_all(db:Database)->dict[str,Any]:
    cfg=runtime_settings(db); sources=load_sources(cfg.sources_file); started=now_utc()
    run_ids={s.key:db.start_scan(s.key,started) for s in sources}; collector=PoliteCollector(cfg)
    summary={"started_at":started,"sources":[],"successes":0,"failures":0,"missing_marked":0}
    def save_result(source, result):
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
    collector.collect(sources,on_result=save_result)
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
                for period in ("daily","weekly","monthly"): print(export_xlsx(db,db.path.parent/"reports",period),flush=True)
            except Exception as exc: print(f"خطا: {exc}",flush=True)
            try: hours=float(json.loads(db.settings().get("scan_interval_hours","24")))
            except (ValueError,TypeError,json.JSONDecodeError): hours=24
            due=time.monotonic()+min(744,max(1,hours))*3600
        time.sleep(min(60,max(1,due-time.monotonic())))
