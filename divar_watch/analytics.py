from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd
from rapidfuzz import fuzz

from .database import Database


def _cluster(rows:list[dict[str,Any]])->list[dict[str,Any]]:
    groups:dict[str,list[tuple[str,str]]]=defaultdict(list); result=[]
    for row in rows:
        category=str(row.get("category") or ""); title=str(row.get("normalized_title") or row.get("title") or "")
        choices=groups[category]; best=None; best_score=0
        for key,sample in choices:
            score=fuzz.token_set_ratio(title,sample)
            if score>best_score: best,best_score=key,score
        if best is None or best_score<91:
            best=f"{category}::{len(choices)+1}"; choices.append((best,title))
        result.append({**row,"cluster_key":best})
    return result


def _hours(start:str|None,end:str|None)->float|None:
    a=pd.to_datetime(start,utc=True,errors="coerce"); b=pd.to_datetime(end,utc=True,errors="coerce")
    if pd.isna(a) or pd.isna(b): return None
    return max(0.0,(b-a).total_seconds()/3600)


def analysis_snapshot(db:Database)->dict[str,Any]:
    rows=_cluster(db.listings()); runs=db.scan_runs(); last=max((r["started_at"] for r in runs),default=None)
    success=sum(1 for r in runs if r["started_at"]==last and r["status"]=="success") if last else 0
    observations=pd.DataFrame(db.observations())
    if not rows:
        return {"listings":[],"active_count":0,"missing_count":0,"category_summary":[],"fast_potential":[],
                "opportunities":[],"trends":[],"scan_runs":runs,"successful_sources_last_run":success}
    frame=pd.DataFrame(rows); active=frame[frame["status"]=="active"].copy(); missing=frame[frame["status"]=="missing"].copy()
    summary=[]
    local_active=active[active['city'].astype(str).str.contains('اردکان|ardakan',case=False,regex=True,na=False)]
    for category,group in local_active.groupby("category",dropna=False):
        prices=pd.to_numeric(group["price_toman"],errors="coerce").dropna().to_numpy(dtype=float)
        summary.append({"category":str(category or "بدون دسته"),"active_count":int(len(group)),"priced_count":int(len(prices)),
                        "mean_price":int(np.mean(prices)) if len(prices) else None,"median_price":int(np.median(prices)) if len(prices) else None,
                        "min_price":int(np.min(prices)) if len(prices) else None,"max_price":int(np.max(prices)) if len(prices) else None})
    summary.sort(key=lambda x:x["active_count"],reverse=True)
    history=frame[frame["missing_since"].notna() & frame['city'].astype(str).str.contains('اردکان|ardakan',case=False,regex=True,na=False)].copy()
    history["duration_hours"]=history.apply(lambda r:_hours(r["first_seen"],r["missing_since"]),axis=1)
    hist={str(k):v for k,v in history.groupby("cluster_key")}; fast=[]
    for row in local_active.to_dict("records"):
        group=hist.get(str(row["cluster_key"]))
        if group is None or group.empty: continue
        durations=pd.to_numeric(group["duration_hours"],errors="coerce").dropna()
        if durations.empty: continue
        prices=pd.to_numeric(group["price_toman"],errors="coerce").dropna(); reference=float(prices.median()) if len(prices) else None
        try: current=float(row.get("price_toman"))
        except (ValueError,TypeError): current=float("nan")
        discount=max(0.0,(reference-current)/reference) if reference and reference>0 and np.isfinite(current) else 0.0
        quick=float((durations<=72).mean()); very=float((durations<=24).mean())
        fast.append({**row,"reference_price":int(reference) if reference else None,"discount_percent":round(discount*100,1),
                     "quick_share_percent":round(quick*100,1),"average_disappearance_hours":round(float(durations.mean()),1),
                     "score":round(100*(.65*very+.35*quick)+min(discount,.5)*40,2)})
    fast.sort(key=lambda x:x["score"],reverse=True)
    opportunities=[]
    for _,group in active.groupby("cluster_key"):
        tehran=group[group["city"].astype(str).str.contains("تهران|tehran",case=False,regex=True,na=False)]
        ardakan=group[group["city"].astype(str).str.contains("اردکان|ardakan",case=False,regex=True,na=False)]
        local=pd.to_numeric(ardakan["price_toman"],errors="coerce").dropna()
        if tehran.empty or local.empty: continue
        reference=float(local.median())
        for item in tehran.to_dict("records"):
            try: buy=float(item["price_toman"])
            except (TypeError,ValueError): continue
            if np.isfinite(buy) and buy>0 and reference>buy:
                opportunities.append({**item,"ardakan_reference_price":int(reference),"gross_margin_toman":int(reference-buy),
                                      "gross_margin_percent":round((reference-buy)/buy*100,1)})
    opportunities.sort(key=lambda x:x["gross_margin_toman"],reverse=True)
    trends=[]
    if not observations.empty:
        observations["observed_at"]=pd.to_datetime(observations["observed_at"],utc=True,errors="coerce")
        observations=observations.dropna(subset=["observed_at"]); observations["day"]=observations["observed_at"].dt.strftime("%Y-%m-%d")
        daily=observations[observations["listed"]==1].groupby("day").agg(listing_observations=("ad_id","count"),median_price=("price_toman","median")).tail(30)
        trends=[{"day":str(day),"listing_observations":int(v.listing_observations),"median_price":int(v.median_price) if pd.notna(v.median_price) else None} for day,v in daily.iterrows()]
    return {"listings":rows,"active_count":int(len(active)),"missing_count":int(len(missing)),"category_summary":summary,
            "fast_potential":fast[:30],"opportunities":opportunities[:100],"trends":trends,"scan_runs":runs,
            "successful_sources_last_run":success}
