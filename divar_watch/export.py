from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from .analytics import analysis_snapshot
from .database import Database


def export_xlsx(db:Database,output_dir:Path,period:str="daily")->Path:
    days={"daily":1,"weekly":7,"monthly":30}
    if period not in days: raise ValueError(f"دوره نامعتبر است: {period}")
    now=datetime.now(UTC); snap=analysis_snapshot(db); observations=pd.DataFrame(db.observations()); period_summary=pd.DataFrame()
    if not observations.empty:
        observations["observed_at"]=pd.to_datetime(observations["observed_at"],utc=True,errors="coerce")
        recent=observations[observations["observed_at"]>=now-timedelta(days=days[period])]
        if not recent.empty:
            period_summary=recent.groupby("source_key").agg(events=("ad_id","count"),unique_ads=("ad_id","nunique"),
                listed=("listed","sum"),median_price=("price_toman","median")).reset_index()
            period_summary=period_summary.rename(columns={"source_key":"منبع","events":"تعداد رخداد","unique_ads":"آگهی یکتا",
                "listed":"مشاهدهٔ فعال","median_price":"میانه قیمت (تومان)"})
    listings=pd.DataFrame(snap["listings"])
    labels={"ad_id":"شناسه","source_key":"منبع","city":"شهر","category":"دسته","title":"عنوان",
        "price_toman":"قیمت (تومان)","published_label":"زمان انتشار درج‌شده","url":"پیوند",
        "first_seen":"اولین مشاهده UTC","last_seen":"آخرین مشاهده UTC","missing_since":"زمان ناپدیدشدن UTC",
        "status":"وضعیت","reference_price":"قیمت مرجع","discount_percent":"ارزان‌تر (%)",
        "quick_share_percent":"سهم ناپدیدشده تا ۷۲ ساعت (%)","average_disappearance_hours":"میانگین زمان (ساعت)",
        "score":"امتیاز تخمینی","ardakan_reference_price":"میانه اردکان","gross_margin_toman":"اختلاف ناخالص تومان",
        "gross_margin_percent":"اختلاف ناخالص (%)","day":"روز UTC","listing_observations":"تعداد مشاهده","median_price":"میانه قیمت"}
    localize=lambda frame:frame.rename(columns=labels)
    sheets=[("گزارش دوره",period_summary),
        ("آگهی‌های فعال",localize(listings[listings.status=="active"].copy()) if not listings.empty else pd.DataFrame()),
        ("ناپدیدشده‌ها",localize(listings[listings.status=="missing"].copy()) if not listings.empty else pd.DataFrame()),
        ("خلاصه دسته‌ها",localize(pd.DataFrame(snap["category_summary"]))),
        ("فروش سریع",localize(pd.DataFrame(snap["fast_potential"]))),
        ("تهران-اردکان",localize(pd.DataFrame(snap["opportunities"]))),
        ("روند روزانه",localize(pd.DataFrame(snap["trends"])))]
    runs=pd.DataFrame(db.scan_runs(limit=100000))
    if not runs.empty:
        started=pd.to_datetime(runs['started_at'],utc=True,errors='coerce')
        runs=runs[started >= now-timedelta(days=days[period])].copy()
        runs=runs.rename(columns={'source_key':'منبع','started_at':'شروع UTC','completed_at':'پایان UTC','status':'وضعیت','item_count':'تعداد','error':'خطا'})
    sheets.append(('عملکرد رصد',runs))
    used={name for name,_ in sheets}
    if not listings.empty:
        for category in sorted(listings["category"].dropna().astype(str).unique()):
            base=re.sub(r"[\\/*?:\[\]]","_",category)[:26] or "دسته"; name=base; suffix=2
            while name in used: name=f"{base[:26]}_{suffix}"; suffix+=1
            used.add(name); sheets.append((name,localize(listings[listings["category"].astype(str)==category].copy())))
    output_dir.mkdir(parents=True,exist_ok=True); path=output_dir/f"divar-{period}-{now:%Y%m%d-%H%M%S}.xlsx"
    with pd.ExcelWriter(path,engine="openpyxl") as writer:
        for name,frame in sheets:
            frame.to_excel(writer,sheet_name=name[:31],index=False); ws=writer.sheets[name[:31]]
            ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
            for col in ws.columns:
                letter=col[0].column_letter; width=min(60,max(12,max((len(str(c.value or "")) for c in col),default=12)+2))
                ws.column_dimensions[letter].width=width
    return path
