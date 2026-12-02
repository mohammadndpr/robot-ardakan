from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs,quote

from fastapi import FastAPI,Request
from fastapi.responses import FileResponse,HTMLResponse,RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .analytics import analysis_snapshot
from .config import load_settings,load_sources
from .database import Database
from .export import export_xlsx
from .service import scan_status,start_background_scan

cfg=load_settings(); db=Database(cfg.database_path)
app=FastAPI(title="رصد آگهی‌های دیوار اردکان",docs_url=None,redoc_url=None)
app.mount("/static",StaticFiles(directory=str(Path(__file__).parent/"static")),name="static")
templates=Jinja2Templates(directory=str(Path(__file__).parent/"templates"))

@app.middleware("http")
async def enforce_trial(request: Request, call_next):
    if os.getenv("DIVAR_TRIAL") == "1":
        from .trial import trial_status
        try:
            valid, _ = trial_status()
        except Exception:
            valid = False
        if not valid:
            return HTMLResponse("<html dir='rtl'><meta charset='utf-8'><h2>مهلت نسخه آزمایشی پایان یافته یا ساعت سیستم نامعتبر است.</h2></html>", status_code=403)
    return await call_next(request)


def _hours(row:dict)->float|None:
    if not row.get("missing_since"): return None
    try: return max(0,(datetime.fromisoformat(row["missing_since"])-datetime.fromisoformat(row["first_seen"])).total_seconds()/3600)
    except (ValueError,TypeError): return None


def _points(trends:list[dict],key:str)->str:
    values=[float(x[key]) for x in trends if x.get(key) is not None]
    if len(values)<2: return ""
    low,high=min(values),max(values); span=high-low or 1; last=max(1,len(values)-1)
    return " ".join(f"{20+760*i/last:.1f},{175-145*(v-low)/span:.1f}" for i,v in enumerate(values))


@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, exc: sqlite3.Error):
    print(f"Database error: {exc}", flush=True)
    return HTMLResponse("<html dir='rtl'><meta charset='utf-8'><h2>خطا در دسترسی به داده‌های برنامه</h2><p>فضای خالی درایو ویندوز، دسترسی پوشه داده و پنجره خطای برنامه را بررسی کنید. فایل‌های داده را حذف نکنید.</p></html>", status_code=500)


@app.get("/",response_class=HTMLResponse)
async def dashboard(request:Request):
    snap=analysis_snapshot(db); q=request.query_params; rows=[]
    for raw in snap["listings"]:
        row=dict(raw); row["hours"]=_hours(row)
        row["duration"]=("زیر ۲۴ ساعت" if row["hours"] is not None and row["hours"]<24 else
            "۲۴ تا ۴۸ ساعت" if row["hours"] is not None and row["hours"]<48 else
            "۴۸ تا ۷۲ ساعت" if row["hours"] is not None and row["hours"]<=72 else "بیش از ۷۲ ساعت" if row["hours"] is not None else "—")
        if q.get("city") and row["city"]!=q["city"]: continue
        if q.get("category") and row["category"]!=q["category"]: continue
        try:
            if q.get("min_price") and (row["price_toman"] is None or row["price_toman"]<int(q["min_price"])): continue
            if q.get("max_price") and (row["price_toman"] is None or row["price_toman"]>int(q["max_price"])): continue
        except ValueError: pass
        h=row["hours"]; band=q.get("duration","")
        if band=="lt24" and not(h is not None and h<24): continue
        if band=="24_48" and not(h is not None and 24<=h<48): continue
        if band=="48_72" and not(h is not None and 48<=h<=72): continue
        if band=="gt72" and not(h is not None and h>72): continue
        rows.append(row)
    rows.sort(key=lambda x:x["last_seen"],reverse=True); rows.sort(key=lambda x:x["status"]!="active")
    return templates.TemplateResponse(request=request,name="index.html",context={
        "snapshot":snap,"rows":rows,"cities":sorted({x["city"] for x in snap["listings"]}),
        "categories":sorted({x["category"] for x in snap["listings"]}),"filters":q,
        "message":q.get("message",""),"listing_chart":_points(snap["trends"],"listing_observations"),
        "price_chart":_points(snap["trends"],"median_price")})


@app.get("/settings",response_class=HTMLResponse)
async def settings_page(request:Request):
    saved=db.settings(); sources=[]; error=""
    try: sources=load_sources(cfg.sources_file)
    except Exception as exc: error=str(exc)
    return templates.TemplateResponse(request=request,name="settings.html",context={
        "interval":saved.get("scan_interval_hours","24").strip('"'),
        "rate":saved.get("min_request_interval_seconds","5").strip('"'),"sources":sources,
        "sources_error":error,"config_path":cfg.sources_file,"message":request.query_params.get("message","")})


@app.post("/settings")
async def save_settings(request:Request):
    form=parse_qs((await request.body()).decode("utf-8",errors="replace"))
    try:
        interval=min(744,max(1,float(form.get("scan_interval_hours",["24"])[0])))
        rate=min(300,max(1,float(form.get("min_request_interval_seconds",["5"])[0])))
        db.record_settings({"scan_interval_hours":interval,"min_request_interval_seconds":rate}); message="تنظیمات ذخیره شد"
    except (TypeError,ValueError): message="مقدار تنظیمات نامعتبر است"
    return RedirectResponse("/settings?message="+quote(message),status_code=303)


@app.get("/api/scan-status")
async def scan_progress():
    return scan_status()


@app.post("/collect")
def collect_now():
    try:
        started=start_background_scan(db)
        message="رصد شروع شد" if started else "رصد از قبل در حال اجرا است"
    except Exception as exc: message=f"خطا در شروع رصد: {str(exc)[:150]}"
    return RedirectResponse("/?message="+quote(message),status_code=303)


@app.get("/export.xlsx")
async def download_report(period:str="daily"):
    if period not in {"daily","weekly","monthly"}: period="daily"
    path=export_xlsx(db,cfg.database_path.parent/"reports",period)
    return FileResponse(path,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",filename=path.name)


@app.get("/health")
async def health(): return {"status":"ok"}
