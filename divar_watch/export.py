"""گزارش اکسل نهایی: چه کالاهایی ارزش خرید دارند، قیمت مناسب خرید، قیمت متداول اردکان و سرعت ناپدیدشدن."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .classify import LABELS
from .database import Database, now_utc
from .market import analysis_snapshot
from .text import jalali_datetime

HEAD_FILL = PatternFill("solid", fgColor="123B5E")
HEAD_FONT = Font(bold=True, color="FFFFFF", name="Tahoma")
BODY_FONT = Font(name="Tahoma", size=10)
THIN = Side(style="thin", color="D9E2EC")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
VERDICT_FILL = {"ارزش خرید دارد": "C8F0D4", "احتمالاً؛ داده کم": "FFF1C2", "پایش": "E4E9EF"}
OUTCOME_FILL = {"sold_likely": "C8F0D4", "uncertain": "FFF1C2", "deleted": "F6D2D2", "expired": "E4E9EF", "reposted": "D9E6FA"}
DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def verdict(c: dict[str, Any]) -> str:
    if c["has_edge"] and c["confidence"] != "پایین":
        return "ارزش خرید دارد"
    return "احتمالاً؛ داده کم" if c["has_edge"] else "پایش"


def _hours(value) -> float | None:
    return None if value is None else round(float(value), 1)


def _sheet(wb: Workbook, title: str, headers: list[str], rows: list[list[Any]], widths: list[int] | None = None,
           money: set[int] | None = None, links: set[int] | None = None, fill_col: tuple[int, dict[str, str]] | None = None):
    safe = re.sub(r"[\\/*?:\[\]]", "_", title)[:31]
    ws = wb.create_sheet(safe)
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for cell in ws[1]:
        cell.fill, cell.font, cell.border = HEAD_FILL, HEAD_FONT, BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 34
    for row in rows:
        ws.append(row)
    for r in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in r:
            cell.font, cell.border = BODY_FONT, BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(cell.value, str) and len(cell.value) > 40)
            if (cell.column - 1) in (money or set()) and isinstance(cell.value, (int, float)):
                cell.number_format = "#,##0"
            if (cell.column - 1) in (links or set()) and isinstance(cell.value, str) and cell.value.startswith("http"):
                cell.hyperlink = cell.value
                cell.value = "مشاهدهٔ آگهی"
                cell.font = Font(name="Tahoma", size=10, color="0563C1", underline="single")
        if fill_col is not None:
            target = r[fill_col[0]]
            color = fill_col[1].get(str(target.value))
            if color:
                target.fill = PatternFill("solid", fgColor=color)
    for i, header in enumerate(headers):
        longest = max([len(str(header))] + [len(str(c.value or "")) for c in ws[get_column_letter(i + 1)][1:200]])
        ws.column_dimensions[get_column_letter(i + 1)].width = (widths[i] if widths else min(48, max(11, longest + 2)))
    ws.freeze_panes = "C2" if len(headers) > 4 else "A2"
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions
    return ws


def export_report(db: Database, output_dir: Path, period: str = "daily") -> Path:
    if period not in DAYS:
        raise ValueError(f"دوره نامعتبر است: {period}")
    now = datetime.now(UTC)
    snap = analysis_snapshot(db, now)
    cfg = db.config()
    rows = snap["listings"]
    home = [r for r in rows if r.get("role") == "home"]
    cut = now - timedelta(days=DAYS[period])
    wb = Workbook()
    wb.remove(wb.active)

    # ── ۱) خلاصه و راهنما ─────────────────────────────────────────────
    ws = wb.create_sheet("خلاصه و راهنما")
    ws.sheet_view.rightToLeft = True
    kpi = snap.get("kpi", {})
    counts = snap.get("outcome_counts", {})
    new_period = sum(1 for r in home if r["first_seen"] >= cut.isoformat())
    gone_period = sum(1 for r in home if r["status"] == "missing" and (r.get("missing_since") or "") >= cut.isoformat())
    storage = db.storage_stats()
    lines: list[tuple[str, Any]] = [
        ("گزارش رصد آگهی‌های اردکان", ""), ("تاریخ گزارش", jalali_datetime(now_utc())),
        ("بازهٔ گزارش دوره‌ای", {"daily": "۲۴ ساعت اخیر", "weekly": "۷ روز اخیر", "monthly": "۳۰ روز اخیر"}[period]),
        ("", ""), ("پوشش داده", ""),
        ("تاریخچهٔ موجود (روز)", snap["coverage_days"]), ("دورهٔ نگهداری (روز، حداقل ۶۰)", cfg["retention_days"]),
        ("آگهی فعال اردکان", snap["home_active"]), ("آگهی فعال شهر مقایسه (تهران)", snap["compare_active"]),
        ("آگهی جدید اردکان در بازهٔ گزارش", new_period), ("آگهی ناپدیدشدهٔ اردکان در بازهٔ گزارش", gone_period),
        ("تعداد کالاهای شناسایی‌شده (خوشه)", kpi.get("clusters", 0)),
        ("", ""), ("نتیجهٔ ناپدیدشدن‌ها (اردکان)", ""),
    ] + [(LABELS[k], counts.get(k, 0)) for k in LABELS] + [
        ("میانهٔ زمان تا ناپدیدشدن فروش محتمل (ساعت)", kpi.get("median_hours")),
        ("سهم فروش محتمل زیر ۲۴ ساعت (٪)", kpi.get("share_lt24")),
        ("", ""), ("فرض‌های محاسبه (از تنظیمات داشبورد)", ""),
        ("سود هدف روی قیمت خرید (٪)", cfg["target_margin_percent"]),
        ("هزینهٔ جانبی حمل/کارمزد روی قیمت فروش (٪)", cfg["overhead_percent"]),
        ("حداکثر عمر آگهی برای تشخیص انقضا (روز)", cfg["ad_lifetime_days"]),
        ("فاصلهٔ رصد اردکان (ساعت)", cfg["home_interval_hours"]), ("فاصلهٔ رصد تهران (ساعت)", cfg["compare_interval_hours"]),
        ("", ""), ("راهنمای ستون‌ها", ""),
        ("قیمت مناسب خرید", "حداکثر قیمتی که با آن، پس از کسر هزینهٔ جانبی، سود هدف حاصل می‌شود: قیمت متداول×(۱−هزینه)÷(۱+سود)"),
        ("قیمت متداول اردکان", "میانهٔ قیمت آگهی‌های مشابه اردکان در ۳۰ روز اخیر"),
        ("سرعت ناپدیدشدن", "میانهٔ ساعت از انتشار (یا اولین مشاهده) تا ناپدیدشدن آگهی‌های «فروش محتمل»"),
        ("ارزش خرید دارد", "حاشیهٔ سود وجود دارد و داده برای اعتماد متوسط/بالا کافی است"),
        ("", ""), ("محدودیت‌ها", ""),
        ("فروش قطعی نیست", "دیوار وضعیت فروش را منتشر نمی‌کند. «فروش محتمل» یک برآورد امتیازی است؛ دلیل هر آگهی در شیت «ناپدیدشده‌ها» آمده است."),
        ("دقت زمانی", f"زمان ناپدیدشدن حداکثر به اندازهٔ فاصلهٔ رصد ({cfg['home_interval_hours']} ساعت) خطا دارد."),
        ("مقایسهٔ تهران", "فقط آگهی‌های همان مدل/ظرفیت مقایسه می‌شوند؛ وضعیت ظاهری، ضمانت و هزینهٔ حمل جدا بررسی شود."),
        ("حجم پایگاه داده", f"{storage['size_mb']} مگابایت، {storage['observations']} رخداد"),
    ]
    for key, value in lines:
        ws.append([key, value])
    for r in ws.iter_rows():
        r[0].font = Font(name="Tahoma", size=10, bold=bool(r[0].value) and r[1].value in ("", None))
        r[1].font = BODY_FONT
        r[1].alignment = Alignment(wrap_text=True, vertical="top")
        r[0].alignment = Alignment(vertical="top", wrap_text=True)
        if r[0].value and r[1].value == "" :
            r[0].fill = PatternFill("solid", fgColor="E6EEF5")
            r[1].fill = PatternFill("solid", fgColor="E6EEF5")
    ws["A1"].font = Font(name="Tahoma", size=14, bold=True)
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 90

    # ── ۲) ۳۰ فرصت برتر ───────────────────────────────────────────────
    opp_headers = ["رتبه", "کالا", "دسته", "ارزش خرید؟", "نوع فرصت", "امتیاز", "اعتماد", "قیمت مناسب خرید (حداکثر، تومان)",
                   "قیمت متداول اردکان (میانه)", "قیمت میانهٔ تهران", "ارزان‌ترین آگهی تهران", "اختلاف تهران-اردکان (٪)",
                   "سود تخمینی هر عدد (تومان)", "آگهی فعال اردکان", "فروش محتمل (کل دوره)", "فروش محتمل در هفته",
                   "میانهٔ ساعت تا ناپدیدشدن", "سهم زیر ۲۴ ساعت (٪)", "سهم زیر ۷۲ ساعت (٪)", "بهترین آگهی خرید", "دلیل"]

    def opp_row(c, rank):
        deal = (c["tehran_deals"] or c["local_deals"] or [None])[0]
        return [rank, c["title"], c["category"], verdict(c), c["kind"], c["score"], c["confidence"], c["buy_max"],
                c["typical_price"], c["tehran_median"], c["tehran_min"], c["gap_pct"], c["profit_toman"],
                c["active_home"], c["sold_count"], c["sold_per_week"], _hours(c["median_hours"]), c["share_lt24"],
                c["share_lt72"], deal["url"] if deal else "", c["reason"]]
    money = {7, 8, 9, 10, 12}
    _sheet(wb, "۳۰ فرصت برتر", opp_headers, [opp_row(c, i) for i, c in enumerate(snap["opportunities"], 1)],
           widths=[6, 34, 16, 16, 26, 8, 9, 16, 16, 16, 16, 12, 16, 10, 10, 10, 12, 10, 10, 14, 60],
           money=money, links={19}, fill_col=(3, VERDICT_FILL))
    _sheet(wb, "همهٔ کالاها", ["رتبه"] + opp_headers[1:],
           [opp_row(c, c["rank"]) for c in snap["clusters"]], money=money, links={19}, fill_col=(3, VERDICT_FILL),
           widths=[6, 34, 16, 16, 26, 8, 9, 16, 16, 16, 16, 12, 16, 10, 10, 10, 12, 10, 10, 14, 60])

    # ── ۳) مقایسهٔ تهران-اردکان ───────────────────────────────────────
    both = [c for c in snap["clusters"] if c["tehran_median"]]
    _sheet(wb, "تهران-اردکان",
           ["کالا", "دسته", "قیمت متداول اردکان", "قیمت میانهٔ تهران", "ارزان‌ترین تهران", "اختلاف (٪)",
            "اختلاف پس از هزینه (٪)", "قیمت مناسب خرید", "تعداد آگهی تهران", "آگهی فعال اردکان", "فروش محتمل"],
           [[c["title"], c["category"], c["typical_price"], c["tehran_median"], c["tehran_min"], c["gap_pct"],
             c["net_gap_pct"], c["buy_max"], c["tehran_count"], c["active_home"], c["sold_count"]]
            for c in sorted(both, key=lambda c: c["gap_pct"] or -999, reverse=True)], money={2, 3, 4, 7})

    # ── ۴) ناپدیدشده‌ها با برچسب فروش ─────────────────────────────────
    gone_rows = []
    for r in sorted([x for x in home if x["status"] == "missing"], key=lambda x: x.get("missing_since") or "", reverse=True):
        why = ""
        try:
            import json as _json
            why = "؛ ".join(_json.loads(r["outcome_reasons"])) if r.get("outcome_reasons") else ""
        except ValueError:
            pass
        manual = {"sold": "فروخته شد", "not_sold": "فروخته نشد"}.get(r.get("manual_outcome") or "", "")
        gone_rows.append([r["title"], r["category"], r.get("price_toman"), LABELS.get(r["effective_outcome"] or "", "نامعلوم"),
                          r.get("outcome_score"), manual, _hours(r["hours"]), jalali_datetime(r.get("published_at_est") or r["first_seen"]),
                          jalali_datetime(r.get("vanished_at_est") or r.get("missing_since")), why, r["url"]])
    _sheet(wb, "ناپدیدشده‌ها", ["عنوان", "دسته", "آخرین قیمت", "نتیجه", "امتیاز فروش", "برچسب دستی", "ساعت تا ناپدیدشدن",
                                "انتشار/اولین مشاهده", "زمان تقریبی ناپدیدشدن", "دلایل", "پیوند"], gone_rows,
           money={2}, links={10}, widths=[38, 16, 14, 14, 10, 12, 12, 18, 18, 70, 14],
           fill_col=(3, {LABELS[k]: v for k, v in OUTCOME_FILL.items()}))

    # ── ۵) دسته‌ها، روند، آگهی‌های فعال، کیفیت داده ───────────────────
    _sheet(wb, "خلاصه دسته‌ها",
           ["دسته", "آگهی فعال", "دارای قیمت", "میانگین قیمت", "میانهٔ قیمت", "کمترین", "بیشترین", "فروش محتمل",
            "فروش در هفته", "میانهٔ ساعت تا ناپدیدشدن", "سهم زیر ۲۴ ساعت (٪)", "کل ناپدیدشده"],
           [[c["category"], c["active_count"], c["priced_count"], c["mean_price"], c["median_price"], c["min_price"],
             c["max_price"], c["sold_count"], c["sold_per_week"], _hours(c["median_hours"]), c["share_lt24"], c["gone_count"]]
            for c in snap["category_summary"]], money={3, 4, 5, 6})
    _sheet(wb, "روند روزانه", ["روز (شمسی)", "آگهی جدید", "ناپدیدشده", "فروش محتمل", "میانهٔ قیمت آگهی‌های جدید"],
           [[jalali_datetime(d["day"] + "T12:00:00+03:30", False), d["new"], d["gone"], d["sold_likely"], d["median_price"]]
            for d in snap["daily_flow"]], money={4})
    active_rows = [[r["title"], r["category"], r.get("price_toman"), jalali_datetime(r["first_seen"]),
                    jalali_datetime(r["last_seen"]), r["url"]] for r in home if r["status"] == "active"][:50000]
    _sheet(wb, "آگهی‌های فعال", ["عنوان", "دسته", "قیمت", "اولین مشاهده", "آخرین مشاهده", "پیوند"], active_rows,
           money={2}, links={5})
    runs = [r for r in snap["scan_runs"] if r["started_at"] >= cut.isoformat()]
    _sheet(wb, "عملکرد رصد", ["منبع", "شروع", "پایان", "وضعیت", "تعداد", "خطا"],
           [[r["source_key"], jalali_datetime(r["started_at"]), jalali_datetime(r.get("completed_at")), r["status"],
             r["item_count"], r.get("error") or ""] for r in runs])

    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"divar-report-{period}-{now:%Y%m%d-%H%M%S}.xlsx"
    wb.save(path)
    return path


export_xlsx = export_report
