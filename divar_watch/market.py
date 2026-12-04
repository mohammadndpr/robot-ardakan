"""تحلیل بازار: خوشه‌بندی کالاهای مشابه، سرعت ناپدیدشدن، تقاضا، رقابت، اختلاف تهران/اردکان و رتبه‌بندی فرصت‌ها."""
from __future__ import annotations

import statistics
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from rapidfuzz import fuzz

from .classify import LABELS, effective_outcome, lifetime_hours, precision_report
from .config import city_role
from .database import Database
from .text import search_query

TEHRAN = ZoneInfo("Asia/Tehran")
CLUSTER_SIMILARITY = 80   # شباهت عنوان پاک‌شده برای ادغام دو آگهی در یک کالا (درون یک گروه مدل)


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def compare_key(block_key: str) -> str:
    """کلید مقایسهٔ بین‌شهری: اگر مدل مشخص باشد دسته نادیده گرفته می‌شود تا «موبایل» اردکان با
    «کالای دیجیتال» تهران یکی شوند؛ در غیر این صورت دسته نیز جزو کلید می‌ماند."""
    parts = (block_key or "").split("|")
    if len(parts) == 3 and not parts[2].startswith("~"):
        return f"{parts[1]}|{parts[2]}"
    return block_key or ""


def build_clusters(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """آگهی‌ها را به خوشهٔ «همان کالا» تقسیم می‌کند: گروه قطعی (برند/مدل/ظرفیت) + شباهت فازی عنوان."""
    blocks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        blocks[compare_key(str(r.get("block_key") or ""))].append(r)
    clusters: dict[str, list[dict[str, Any]]] = {}
    for key, members in blocks.items():
        if "~" not in key:
            # مدل/برند/ظرفیت مشخص است: کلمات توصیفی فروشنده (تمیز، فوری…) کالا را تقسیم نمی‌کنند
            clusters[f"{key}#1"] = members
            continue
        centres: list[tuple[str, str]] = []
        for r in sorted(members, key=lambda x: str(x.get("clean_title") or "")):
            title = str(r.get("clean_title") or r.get("normalized_title") or "")
            best, best_score = None, 0.0
            for cid, sample in centres:
                score = fuzz.token_sort_ratio(title, sample)
                if score > best_score:
                    best, best_score = cid, score
            if best is None or best_score < CLUSTER_SIMILARITY:
                best = f"{key}#{len(centres) + 1}"
                centres.append((best, title))
                clusters[best] = []
            clusters[best].append(r)
    return clusters


def _percentile_rank(value: float, population: list[float]) -> float:
    if not population:
        return 0.0
    below = sum(1 for x in population if x < value)
    equal = sum(1 for x in population if x == value)
    return 100.0 * (below + 0.5 * equal) / len(population)


def first_scan_map(rows: list[dict[str, Any]]) -> dict[str, datetime]:
    out: dict[str, datetime] = {}
    for r in rows:
        seen = _dt(r.get("first_seen"))
        if seen and (r["source_key"] not in out or seen < out[r["source_key"]]):
            out[r["source_key"]] = seen
    return out


def is_bootstrap(row: dict[str, Any], first_scan: dict[str, datetime]) -> bool:
    """آگهی‌هایی که در اولین اسکن منبع دیده شدند و سن واقعی‌شان نامعلوم است."""
    seen = _dt(row.get("first_seen"))
    base = first_scan.get(row["source_key"])
    return bool(row.get("published_at_est") is None and seen and base and seen <= base + timedelta(hours=2))


def _median(values: list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _reason(c: dict[str, Any]) -> str:
    bits = []
    if c["median_hours"] is not None:
        bits.append(f"آگهی‌های مشابه معمولاً ظرف {c['median_hours']:.0f} ساعت ناپدید می‌شوند")
    if c["share_lt24"] is not None and c["share_lt24"] >= 50:
        bits.append(f"{c['share_lt24']:.0f}٪ آن‌ها زیر ۲۴ ساعت")
    if c["tehran_median"] and c["gap_pct"] is not None and c["gap_pct"] > 0:
        bits.append(f"قیمت میانهٔ تهران {c['gap_pct']:.0f}٪ کمتر از اردکان است")
    if c["local_deals"]:
        bits.append(f"{len(c['local_deals'])} آگهی فعال در اردکان زیر قیمت مناسب خرید است")
    if c["active_home"] <= 2 and c["sold_count"] >= 2:
        bits.append("عرضهٔ فعال کم و فروش تکرارشده")
    return "؛ ".join(bits) or "داده برای توضیح کافی نیست"


def analysis_snapshot(db: Database, now: datetime | None = None) -> dict[str, Any]:
    cfg = db.config()
    now = now or datetime.now(UTC)
    rows = db.listings()
    runs = db.scan_runs()
    last_start = max((r["started_at"] for r in runs), default=None)
    successful_last = sum(1 for r in runs if r["started_at"] == last_start and r["status"] == "success") if last_start else 0
    empty = {"listings": [], "active_count": 0, "missing_count": 0, "home_active": 0, "compare_active": 0,
             "category_summary": [], "clusters": [], "opportunities": [], "all_opportunities": [], "trends": [],
             "daily_flow": [], "outcome_counts": {}, "scan_runs": runs, "labels": LABELS,
             "kpi": {"sold_7d": 0, "sold_total": 0, "median_hours": None, "share_lt24": None, "categories": 0,
                     "clusters": 0, "opportunities": 0, "last_scan": None},
             "successful_sources_last_run": successful_last, "coverage_days": 0, "precision": precision_report(db)}
    if not rows:
        return empty

    first_scan = first_scan_map(rows)
    for r in rows:
        r["role"] = city_role(r["city"])
        r["effective_outcome"] = effective_outcome(r) if r["status"] == "missing" else None
        r["hours"] = lifetime_hours(r) if r["status"] == "missing" else None
        r["bootstrap"] = is_bootstrap(r, first_scan) if r["status"] == "missing" else False

    earliest = min(_dt(r["first_seen"]) for r in rows)
    coverage_days = max(1.0, min(float(cfg["retention_days"]), (now - earliest).total_seconds() / 86400))
    margin = float(cfg["target_margin_percent"]) / 100
    overhead = float(cfg["overhead_percent"]) / 100
    recent_cut = now - timedelta(days=30)
    tehran_cut = now - timedelta(days=7)
    # تحلیل قیمت فعلی مخصوص اردکان و تهران است؛ شهرهای دیگر وارد میانهٔ تهران نمی‌شوند.
    clusters_raw = build_clusters([r for r in rows if r["role"] == "home" or r["city"] == "تهران"])

    summaries: list[dict[str, Any]] = []
    for cid, members in clusters_raw.items():
        home = [m for m in members if m["role"] == "home"]
        away = [m for m in members if m["role"] == "compare"]
        home_active = [m for m in home if m["status"] == "active"]
        priced_recent = [m["price_toman"] for m in home if m.get("price_toman") and (_dt(m["last_seen"]) or now) >= recent_cut]
        typical = _median(priced_recent)
        sold = [m for m in home if m["status"] == "missing" and m["effective_outcome"] == "sold_likely"]
        durations = [m["hours"] for m in sold if m["hours"] is not None and not m["bootstrap"]]
        med_h = _median(durations)
        lt24 = 100.0 * sum(1 for h in durations if h <= 24) / len(durations) if durations else None
        lt72 = 100.0 * sum(1 for h in durations if h <= 72) / len(durations) if durations else None
        away_prices = [m["price_toman"] for m in away if m["status"] == "active" and m.get("price_toman")
                       and (_dt(m["last_seen"]) or now) >= tehran_cut]
        tehran_med = _median(away_prices)
        # سود هدف روی هزینهٔ خرید؛ هزینهٔ جانبی (حمل/کارمزد) روی قیمت فروش: فروش*(1-o) >= خرید*(1+m)
        buy_max = (typical * (1 - overhead) / (1 + margin) // 10_000) * 10_000 if typical else None   # گرد به پایین تا ۱۰ هزار تومان
        gap_pct = (typical - tehran_med) / tehran_med * 100 if typical and tehran_med else None
        net_pct = (typical * (1 - overhead) - tehran_med) / tehran_med * 100 if typical and tehran_med else None
        local_deals = sorted([m for m in home_active if buy_max and m.get("price_toman") and m["price_toman"] <= buy_max],
                             key=lambda m: m["price_toman"])[:3]
        tehran_deals = sorted([m for m in away if m["status"] == "active" and buy_max and m.get("price_toman")
                               and m["price_toman"] <= buy_max], key=lambda m: m["price_toman"])[:3]
        top_clean = Counter(str(m.get("clean_title") or "") for m in members).most_common(1)[0][0]
        titled = sorted([m for m in members if str(m.get("clean_title") or "") == top_clean], key=lambda m: len(m["title"]))
        category = Counter(m["category"] for m in (home or members)).most_common(1)[0][0]
        cheapest_local = min((m["price_toman"] for m in home_active if m.get("price_toman")), default=None)
        ref_cost = tehran_med or cheapest_local
        profit = (typical * (1 - overhead) - ref_cost) if typical and ref_cost else None
        if net_pct is not None and gap_pct is not None and gap_pct > 0:
            edge_pct = max(0.0, net_pct)
        elif typical and cheapest_local:
            edge_pct = max(0.0, (typical - cheapest_local) / typical * 100)
        else:
            edge_pct = 0.0
        tehran_ok = bool(tehran_med and buy_max and tehran_med <= buy_max)
        has_edge = bool(tehran_deals or local_deals or tehran_ok)
        kind = ("خرید از تهران و فروش در اردکان" if tehran_ok else "خرید موردی از تهران" if tehran_deals else
                "خرید زیر قیمت در اردکان" if local_deals else "پایش (فعلاً حاشیهٔ سود ندارد)")
        confidence = ("بالا" if len(sold) >= 5 and (len(away_prices) >= 3 or local_deals) else
                      "متوسط" if len(sold) >= 2 else "پایین")
        summaries.append({
            "id": cid, "title": titled[0]["title"], "clean_title": top_clean, "category": category,
            "active_home": len(home_active), "home_total": len(home), "tehran_count": len(away_prices),
            "typical_price": int(typical) if typical else None, "buy_max": int(buy_max) if buy_max else None,
            "tehran_median": int(tehran_med) if tehran_med else None,
            "tehran_min": int(min(away_prices)) if away_prices else None,
            "gap_pct": round(gap_pct, 1) if gap_pct is not None else None,
            "net_gap_pct": round(net_pct, 1) if net_pct is not None else None,
            "profit_toman": int(profit) if profit else None, "edge_pct": round(edge_pct, 1),
            "sold_count": len(sold), "sold_per_week": round(len(sold) / (coverage_days / 7), 2),
            "median_hours": round(med_h, 1) if med_h is not None else None,
            "share_lt24": round(lt24, 1) if lt24 is not None else None,
            "share_lt72": round(lt72, 1) if lt72 is not None else None,
            "sell_through": round(100 * len(sold) / (len(sold) + len(home_active)), 1) if (sold or home_active) else 0.0,
            "kind": kind, "has_edge": has_edge, "confidence": confidence,
            "local_deals": [{"title": m["title"], "price": m["price_toman"], "url": m["url"]} for m in local_deals],
            "tehran_deals": [{"title": m["title"], "price": m["price_toman"], "url": m["url"]} for m in tehran_deals],
            "query": search_query(top_clean), "samples": len(members),
        })

    # امتیازدهی: وزن‌ها از تنظیمات؛ هر مؤلفه ۰ تا ۱۰۰
    sold_rates = [c["sold_per_week"] for c in summaries if c["sold_count"] > 0]
    profits = [c["profit_toman"] for c in summaries if c["profit_toman"] and c["profit_toman"] > 0]
    weights = {k: float(cfg[f"weight_{k}"]) for k in ("speed", "demand", "margin", "competition", "profit")}
    total_w = sum(weights.values()) or 1.0
    for c in summaries:
        if c["median_hours"] is None:
            time_score = 0.0
        else:
            time_score = 100.0 if c["median_hours"] <= 12 else max(0.0, 100.0 * (168 - c["median_hours"]) / (168 - 12))
        comp = {"speed": 0.6 * time_score + 0.4 * (c["share_lt24"] or 0.0),
                "demand": _percentile_rank(c["sold_per_week"], sold_rates) if c["sold_count"] > 0 else 0.0,
                "margin": min(100.0, c["edge_pct"] / 40 * 100),
                "competition": c["sell_through"],
                "profit": _percentile_rank(c["profit_toman"], profits) if c["profit_toman"] and c["profit_toman"] > 0 else 0.0}
        c["components"] = {k: round(v, 1) for k, v in comp.items()}
        c["score"] = round(sum(weights[k] * comp[k] for k in comp) / total_w, 1)
        c["reason"] = _reason(c)
    ranked = sorted([c for c in summaries if c["typical_price"]], key=lambda c: c["score"], reverse=True)
    for i, c in enumerate(ranked, 1):
        c["rank"] = i
    all_opps = [c for c in ranked if c["has_edge"]]
    opportunities = all_opps[:30]
    for i, c in enumerate(opportunities, 1):
        c["opp_rank"] = i

    home_rows = [r for r in rows if r["role"] == "home"]
    away_active = [r for r in rows if r["city"] == "تهران" and r["status"] == "active"]
    active_home = [r for r in home_rows if r["status"] == "active"]
    missing_home = [r for r in home_rows if r["status"] == "missing"]
    outcome_counts = Counter(r["effective_outcome"] or "unknown" for r in missing_home)

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in home_rows:
        by_cat[r["category"] or "بدون دسته"].append(r)
    category_summary = []
    for cat, group in by_cat.items():
        act = [g for g in group if g["status"] == "active"]
        prices = [g["price_toman"] for g in act if g.get("price_toman")]
        sold = [g for g in group if g["effective_outcome"] == "sold_likely"]
        durs = [g["hours"] for g in sold if g["hours"] is not None and not g["bootstrap"]]
        category_summary.append({
            "category": cat, "active_count": len(act), "priced_count": len(prices),
            "mean_price": int(statistics.mean(prices)) if prices else None,
            "median_price": int(statistics.median(prices)) if prices else None,
            "min_price": min(prices) if prices else None, "max_price": max(prices) if prices else None,
            "sold_count": len(sold), "sold_per_week": round(len(sold) / (coverage_days / 7), 2),
            "median_hours": round(statistics.median(durs), 1) if durs else None,
            "share_lt24": round(100 * sum(1 for h in durs if h <= 24) / len(durs), 1) if durs else None,
            "gone_count": len([g for g in group if g["status"] == "missing"]),
        })
    category_summary.sort(key=lambda x: (x["active_count"], x["sold_count"]), reverse=True)

    # جریان روزانه به وقت تهران: آگهی جدید و ناپدیدشده
    flow: dict[str, dict[str, Any]] = defaultdict(lambda: {"new": 0, "gone": 0, "sold_likely": 0, "prices": []})
    start_day = (now - timedelta(days=60)).astimezone(TEHRAN).date()
    for r in home_rows:
        born = _dt(r["first_seen"])
        if born and born.astimezone(TEHRAN).date() >= start_day:
            f = flow[born.astimezone(TEHRAN).date().isoformat()]
            f["new"] += 1
            if r.get("price_toman"):
                f["prices"].append(r["price_toman"])
        gone = _dt(r.get("vanished_at_est") or r.get("missing_since"))
        if gone and r["status"] == "missing" and gone.astimezone(TEHRAN).date() >= start_day:
            f = flow[gone.astimezone(TEHRAN).date().isoformat()]
            f["gone"] += 1
            if r["effective_outcome"] == "sold_likely":
                f["sold_likely"] += 1
    daily_flow = [{"day": d, "new": v["new"], "gone": v["gone"], "sold_likely": v["sold_likely"],
                   "median_price": int(statistics.median(v["prices"])) if v["prices"] else None}
                  for d, v in sorted(flow.items())]
    trends = [{"day": x["day"], "listing_observations": x["new"], "median_price": x["median_price"]} for x in daily_flow]

    all_durs = [r["hours"] for r in missing_home if r["effective_outcome"] == "sold_likely"
                and r["hours"] is not None and not r["bootstrap"]]
    week_cut = now - timedelta(days=7)
    sold_7d = sum(1 for r in missing_home if r["effective_outcome"] == "sold_likely"
                  and (_dt(r.get("vanished_at_est") or r.get("missing_since")) or now) >= week_cut)
    kpi = {"sold_7d": sold_7d, "sold_total": outcome_counts.get("sold_likely", 0),
           "median_hours": round(statistics.median(all_durs), 1) if all_durs else None,
           "share_lt24": round(100 * sum(1 for h in all_durs if h <= 24) / len(all_durs), 1) if all_durs else None,
           "categories": len([c for c in category_summary if c["active_count"] or c["gone_count"]]),
           "clusters": len(summaries), "opportunities": len(all_opps),
           "last_scan": max((r["completed_at"] for r in runs if r.get("completed_at")), default=None)}

    return {"listings": rows, "active_count": len(active_home) + len(away_active),
            "missing_count": len(missing_home), "home_active": len(active_home), "compare_active": len(away_active),
            "category_summary": category_summary, "clusters": ranked, "opportunities": opportunities,
            "all_opportunities": all_opps, "trends": trends, "daily_flow": daily_flow,
            "outcome_counts": dict(outcome_counts), "kpi": kpi, "scan_runs": runs,
            "successful_sources_last_run": successful_last, "coverage_days": round(coverage_days, 1),
            "precision": precision_report(db), "labels": LABELS}


# کش کوتاه‌مدت: تحلیل کامل برای هر درخواست صفحه سنگین است
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def cached_snapshot(db: Database, ttl: float = 45.0, force: bool = False) -> dict[str, Any]:
    key = str(db.path)
    hit = _cache.get(key)
    if hit and not force and time.monotonic() - hit[0] < ttl:
        return hit[1]
    snap = analysis_snapshot(db)
    _cache[key] = (time.monotonic(), snap)
    return snap


def invalidate_cache() -> None:
    _cache.clear()


def targeted_queries(snapshot: dict[str, Any], limit: int) -> list[dict[str, str]]:
    """پرتقاضاترین کالاهای اردکان که باید در تهران جستجو شوند."""
    picks = sorted([c for c in snapshot.get("clusters", []) if c["query"] and c["clean_title"]],
                   key=lambda c: (c["sold_per_week"], c["active_home"]), reverse=True)[:int(limit)]
    seen: set[str] = set()
    out = []
    for c in picks:
        if c["query"] in seen:
            continue
        seen.add(c["query"])
        out.append({"query": c["query"], "category": c["category"]})
    return out
