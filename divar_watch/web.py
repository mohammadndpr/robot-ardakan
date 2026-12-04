from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Undefined

from .catalog import top_slug, city_choices, selected_cities
from .classify import LABELS, lifetime_hours, precision_report
from .config import APP_LIMITS, NON_GOODS_SLUGS, load_settings, load_sources
from .database import Database
from .export import export_report
from .market import cached_snapshot, invalidate_cache
from .service import scan_status, start_background_discovery, start_background_scan
from .text import jalali_datetime, to_fa

cfg = load_settings()
db = Database(cfg.database_path)
app = FastAPI(title="رصد آگهی‌های دیوار اردکان", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
REPORT_DIR = cfg.database_path.parent / "reports"


# ---------------------------------------------------------------- فیلترهای قالب
def _blank(value) -> bool:
    return value is None or value == "" or isinstance(value, Undefined)


def f_toman(value) -> str:
    return "—" if _blank(value) else to_fa(f"{int(value):,}".replace(",", "٬"))


def f_mtoman(value) -> str:
    """قیمت فشرده: ۸٫۲ میلیون / ۱٫۴ میلیارد."""
    if _blank(value):
        return "—"
    v = float(value)
    if v >= 1e9:
        return to_fa(f"{v / 1e9:.2f}".rstrip("0").rstrip(".").replace(".", "٫")) + " میلیارد"
    if v >= 1e6:
        return to_fa(f"{v / 1e6:.1f}".rstrip("0").rstrip(".").replace(".", "٫")) + " میلیون"
    return f_toman(v)


def f_num(value, digits: int = 1) -> str:
    if _blank(value):
        return "—"
    v = float(value)
    return to_fa((f"{v:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{v:.0f}").replace(".", "٫"))


def f_hours(value) -> str:
    if _blank(value):
        return "—"
    v = float(value)
    return f"{f_num(v * 60, 0)} دقیقه" if v < 1 else (f"{f_num(v)} ساعت" if v < 48 else f"{f_num(v / 24)} روز")


templates.env.filters.update({"toman": f_toman, "mtoman": f_mtoman, "num": f_num, "fa": to_fa, "hours": f_hours,
                              "jdt": jalali_datetime, "jd": lambda v: jalali_datetime(v, False)})
templates.env.globals.update({"LABELS": LABELS})


# ------------------------------------------------------------------- میان‌افزار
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


@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, exc: sqlite3.Error):
    print(f"Database error: {exc}", flush=True)
    return HTMLResponse("<html dir='rtl'><meta charset='utf-8'><h2>خطا در دسترسی به داده‌های برنامه</h2><p>فضای خالی دیسک و دسترسی پوشه داده را بررسی کنید. فایل‌های داده را حذف نکنید.</p></html>", status_code=500)


async def form(request: Request) -> dict[str, str]:
    raw = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    return {k: v[-1] for k, v in raw.items()}


def go(path: str, message: str = "") -> RedirectResponse:
    sep = "&" if "?" in path else "?"
    return RedirectResponse(path + (f"{sep}message={quote(message)}" if message else ""), status_code=303)


def page(request: Request, name: str, active: str, **ctx):
    app_cfg = db.config()
    return templates.TemplateResponse(request=request, name=name, context={
        "active": active, "message": request.query_params.get("message", ""), "app_cfg": app_cfg, **ctx})


def schedule_info() -> dict:
    app_cfg, now = db.config(), datetime.now(UTC)
    out = {}
    for key, interval in (("home", "home_interval_hours"), ("compare", "compare_interval_hours")):
        last = db.last_run(key)
        hours = float(app_cfg[interval])
        nxt = (datetime.fromisoformat(last) + timedelta(hours=hours)) if last else None
        raw = db.settings().get(f"last_duration_{key}")
        duration = json.loads(raw) if raw else None
        out[key] = {"last": last, "next": nxt.isoformat() if nxt else None, "interval": hours, "duration": duration,
                    "overdue": bool(nxt and nxt < now),
                    "too_slow": bool(duration and duration > hours * 3600 * 0.8)}
    return out


# ------------------------------------------------------------------ صفحه‌ها
@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    snap = cached_snapshot(db)
    return page(request, "dashboard.html", "dashboard", snap=snap, top=snap["opportunities"][:6],
                categories=snap["category_summary"][:8], schedule=schedule_info(), storage=db.storage_stats(),
                flow=[{**d, "label": jalali_datetime(d["day"] + "T12:00:00+03:30", False)[5:]} for d in snap["daily_flow"][-30:]], outcomes=[{"key": k, "label": LABELS[k], "n": snap["outcome_counts"].get(k, 0)} for k in LABELS])


@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities(request: Request):
    snap = cached_snapshot(db)
    show_all = request.query_params.get("all") == "1"
    rows = snap["clusters"][:300] if show_all else snap["opportunities"]
    return page(request, "opportunities.html", "opportunities", snap=snap, rows=rows, show_all=show_all,
                categories=sorted({c["category"] for c in rows}))


@app.get("/listings", response_class=HTMLResponse)
async def listings(request: Request):
    q = request.query_params
    def num(key):
        try:
            return int(re.sub(r"\D", "", q.get(key, ""))) if q.get(key) else None
        except ValueError:
            return None
    size, number = 50, max(1, int(q.get("page", "1") or 1)) if q.get("page", "1").isdigit() else 1
    max_hours = {"lt24": 24, "lt72": 72}.get(q.get("speed", ""))
    rows, total = db.search_listings(city=q.get("city", ""), category=q.get("category", ""), status=q.get("status", ""),
                                     outcome=q.get("outcome", ""), min_price=num("min_price"), max_price=num("max_price"),
                                     query=q.get("q", "").strip(), max_hours=max_hours, sort=q.get("sort", "last_seen"),
                                     limit=size, offset=(number - 1) * size)
    for r in rows:
        r["hours"] = lifetime_hours(r) if r["status"] == "missing" else None
        manual = {"sold": "sold_likely", "not_sold": "deleted"}.get(r.get("manual_outcome") or "")
        r["effective_outcome"] = manual or r.get("outcome")
        r["reasons"] = json.loads(r["outcome_reasons"]) if r.get("outcome_reasons") else []
    snap = cached_snapshot(db)
    with db.connection() as conn:
        cities = [x[0] for x in conn.execute("SELECT DISTINCT city FROM listings ORDER BY city")]
        cats = [x[0] for x in conn.execute("SELECT DISTINCT category FROM listings ORDER BY category")]
    query_wo_page = "&".join(f"{k}={quote(v)}" for k, v in q.items() if k not in ("page", "message") and v)
    return page(request, "listings.html", "listings", rows=rows, total=total, page_no=number, size=size,
                pages=max(1, -(-total // size)), filters=q, cities=cities, cats=cats, snap=snap, qs=query_wo_page)


@app.post("/listings/label")
async def label_listing(request: Request):
    data = await form(request)
    value = data.get("value") or None
    db.set_manual_outcome(data.get("ad_id", ""), value if value in ("sold", "not_sold") else None)
    invalidate_cache()
    return RedirectResponse(data.get("next") or "/sales", status_code=303)


@app.get("/categories", response_class=HTMLResponse)
async def categories(request: Request):
    snap = cached_snapshot(db)
    stats = {c["category"]: c for c in snap["category_summary"]}
    include = bool(db.config()["include_non_goods"])
    mains = [s for s in load_sources(cfg.sources_file) if s.role == "home"]
    catalog = db.catalog()
    tree = []
    for m in mains:
        skipped = (not include) and top_slug(m.url) in NON_GOODS_SLUGS
        kids = [c for c in catalog if c["kind"] == "sub" and c["parent_key"] == m.key]
        tree.append({"main": m, "skipped": skipped, "kids": kids, "stat": stats.get(m.category)})
    targeted = [c for c in catalog if c["kind"] == "targeted"]
    return page(request, "categories.html", "categories", tree=tree, stats=stats, targeted=targeted, snap=snap,
                last_discovery=db.last_run("discovery"))


@app.post("/categories/toggle")
async def toggle_category(request: Request):
    data = await form(request)
    db.set_catalog_enabled(data.get("key", ""), data.get("enabled") == "1")
    return go("/categories")


@app.post("/categories/discover")
async def discover():
    ok = start_background_discovery(db)
    return go("/categories", "کشف دسته‌ها شروع شد" if ok else "رصد در حال اجرا است؛ بعداً تلاش کنید")


@app.get("/sales", response_class=HTMLResponse)
async def sales(request: Request):
    snap = cached_snapshot(db)
    queue, _ = db.search_listings(status="missing", sort="first_seen", limit=400)
    review = []
    for r in queue:
        if r.get("manual_outcome") or r.get("outcome") not in ("sold_likely", "uncertain"):
            continue
        r["hours"] = lifetime_hours(r)
        r["reasons"] = json.loads(r["outcome_reasons"]) if r.get("outcome_reasons") else []
        review.append(r)
        if len(review) >= 25:
            break
    return page(request, "sales.html", "sales", snap=snap, review=review, precision=precision_report(db),
                outcomes=[{"key": k, "label": LABELS[k], "n": snap["outcome_counts"].get(k, 0)} for k in LABELS])


@app.get("/reports", response_class=HTMLResponse)
async def reports(request: Request):
    files = []
    if REPORT_DIR.exists():
        for p in sorted(REPORT_DIR.glob("*.xlsx"), key=lambda x: x.stat().st_mtime, reverse=True)[:30]:
            st = p.stat()
            files.append({"name": p.name, "size_kb": round(st.st_size / 1024), "when": datetime.fromtimestamp(st.st_mtime, UTC).isoformat()})
    return page(request, "reports.html", "reports", files=files, snap=cached_snapshot(db))


@app.get("/reports/file/{name}")
async def report_file(name: str):
    path = REPORT_DIR / name
    if not re.fullmatch(r"[\w\-.]+\.xlsx", name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=name)


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    return page(request, "settings.html", "settings", limits=APP_LIMITS, schedule=schedule_info(), storage=db.storage_stats())


@app.get("/cities", response_class=HTMLResponse)
async def cities_page(request: Request):
    cities = [c for c in city_choices() if c["slug"] not in ("ardakan", "tehran")]
    selected = {c["id"] for c in selected_cities(db)}
    return page(request, "cities.html", "cities", cities=cities, selected=selected)


@app.post("/cities")
async def save_cities(request: Request):
    raw = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    valid = {str(c["id"]) for c in city_choices() if c["slug"] not in ("ardakan", "tehran")}
    ids = sorted({int(i) for i in raw.get("city", []) if i in valid})
    db.record_settings({"extra_city_ids": ids})
    return go("/cities", "شهرهای انتخاب‌شده ذخیره شد")


@app.post("/settings")
async def save_settings(request: Request):
    data = await form(request)
    values, bad = {}, []
    for key, (_, low, high) in APP_LIMITS.items():
        if key in data and data[key].strip():
            try:
                values[key] = min(high, max(low, float(data[key].replace("٫", "."))))
            except ValueError:
                bad.append(key)
    values["include_non_goods"] = data.get("include_non_goods") == "1"
    w = sum(values.get(f"weight_{k}", 0) for k in ("speed", "demand", "margin", "competition", "profit"))
    if w <= 0:
        return go("/settings", "حداقل یکی از وزن‌های امتیازدهی باید بزرگ‌تر از صفر باشد")
    db.record_settings(values)
    invalidate_cache()
    return go("/settings", "تنظیمات ذخیره شد" + (f" (مقدار نامعتبر نادیده گرفته شد: {', '.join(bad)})" if bad else ""))


# ---------------------------------------------------------------------- API/عملیات
@app.get("/api/scan-status")
async def scan_progress():
    return {**scan_status(), "schedule": schedule_info()}


@app.post("/collect")
def collect_now(request: Request):
    scope = request.query_params.get("scope", "home")
    scope = scope if scope in ("home", "compare", "all") else "home"
    try:
        message = "رصد شروع شد" if start_background_scan(db, scope) else "رصد از قبل در حال اجرا است"
    except Exception as exc:
        message = f"خطا در شروع رصد: {str(exc)[:150]}"
    return go(request.headers.get("referer", "/").split(request.url.netloc)[-1] or "/", message)


@app.get("/export.xlsx")
async def download_report(period: str = "daily"):
    if period not in {"daily", "weekly", "monthly"}:
        period = "daily"
    path = export_report(db, REPORT_DIR, period)
    return FileResponse(path, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=path.name)


@app.get("/health")
async def health():
    return {"status": "ok"}
