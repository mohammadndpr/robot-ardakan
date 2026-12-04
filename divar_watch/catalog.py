"""کشف خودکار همهٔ دسته‌های اردکان و ساخت فهرست نهایی منابع رصد.

sources.toml فقط دسته‌های اصلی را دارد. این ماژول صفحهٔ هر دستهٔ اصلی را می‌خواند، پیوند زیردسته‌ها را
استخراج و در جدول catalog ذخیره می‌کند. کاربر در داشبورد می‌تواند هر دسته را فعال/غیرفعال کند.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from collections import Counter
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

from .config import NON_GOODS_SLUGS, Settings, Source, load_sources
from .database import Database
from .text import normalize_text

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-_]*$")
_COUNT_SUFFIX = re.compile(r"[\s\d۰-۹٠-٩,٬.]+$")


def city_slug(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    return parts[1] if len(parts) >= 2 and parts[0] == "s" else ""


def top_slug(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    return parts[2] if len(parts) >= 3 else ""


def parse_category_links(html: str, page_url: str) -> list[dict[str, str]]:
    """پیوندهای دستهٔ هم‌شهر را از HTML بیرون می‌کشد (بدون فیلتر/جستجو و حداکثر دو سطح)."""
    city = city_slug(page_url)
    if not city:
        return []
    found: dict[str, dict[str, str]] = {}
    for anchor in BeautifulSoup(html, "html.parser").select("a[href]"):
        parsed = urlparse(urljoin(page_url, str(anchor.get("href", ""))))
        if parsed.hostname not in ("divar.ir", "www.divar.ir") or parsed.query or parsed.fragment:
            continue
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) < 3 or parts[0] != "s" or parts[1] != city or len(parts) > 4:
            continue
        slug = "/".join(parts[2:])
        if not all(_SLUG_RE.match(p) for p in parts[2:]):
            continue
        label = _COUNT_SUFFIX.sub("", anchor.get_text(" ", strip=True) or str(anchor.get("aria-label") or "")).strip()
        if not label or len(label) > 60:
            continue
        found.setdefault(slug, {"slug": slug, "label": label, "url": f"https://divar.ir/s/{city}/{slug}"})
    return list(found.values())


def build_catalog_rows(main: Source, links: list[dict[str, str]], known_top: set[str],
                       include_non_goods: bool) -> list[dict[str, Any]]:
    """زیردسته‌های یک دستهٔ اصلی؛ دسته‌های اصلی دیگر و دستهٔ خود منبع حذف می‌شوند."""
    own = top_slug(main.url)
    prefix = city_slug(main.url)
    rows = []
    for link in links:
        slug = link["slug"]
        if slug == own or slug in known_top:
            continue
        if not include_non_goods and slug.split("/")[0] in NON_GOODS_SLUGS:
            continue
        rows.append({"key": f"{prefix}-{slug.replace('/', '-')}", "name": f"{main.city} - {link['label']}",
                     "city": main.city, "category": link["label"], "url": link["url"],
                     "parent_key": main.key, "depth": 1, "kind": "sub", "enabled": 1})
    return rows


def discover_home_categories(db: Database, collector, settings: Settings) -> dict[str, Any]:
    """صفحهٔ هر دستهٔ اصلی اردکان را می‌خواند و زیردسته‌ها را در catalog ثبت می‌کند."""
    cfg = db.config()
    include = bool(cfg["include_non_goods"])
    mains = [s for s in load_sources(settings.sources_file) if s.role == "home"
             and (include or top_slug(s.url) not in NON_GOODS_SLUGS)]
    known_top = {top_slug(s.url) for s in load_sources(settings.sources_file)}
    pages = collector.fetch_pages([s.url for s in mains])
    added = total = 0
    errors: list[str] = []
    for main in mains:
        html = pages.get(main.url)
        if isinstance(html, Exception) or html is None:
            errors.append(f"{main.name}: {html}")
            continue
        rows = build_catalog_rows(main, parse_category_links(html, main.url), known_top, include)
        total += len(rows)
        added += db.upsert_catalog(rows)
    db.mark_run("discovery")
    return {"mains": len(mains), "found": total, "added": added, "errors": errors}


def city_choices() -> list[dict[str, Any]]:
    data = json.loads((Path(__file__).parent / "static" / "cities.json").read_text(encoding="utf-8"))
    provinces = {p["id"]: p["name"] for p in data["provinces"]}
    counts = Counter(c["name"] for c in data["cities"])
    return [{**c, "province": provinces.get(c["p"], ""),
             "display_name": f'{c["name"]} ({provinces.get(c["p"], "")})' if counts[c["name"]] > 1 else c["name"]}
            for c in data["cities"]]


def selected_cities(db: Database) -> list[dict[str, Any]]:
    try:
        ids = json.loads(db.settings().get("extra_city_ids", "[]"))
        if not isinstance(ids, list):
            return []
        ids = {str(i) for i in ids}
    except (ValueError, TypeError):
        return []
    return [c for c in city_choices() if str(c["id"]) in ids and c["slug"] not in ("ardakan", "tehran")]


def extra_city_sources(db: Database, settings: Settings) -> list[Source]:
    # دسته‌های شهرهای افزوده همان دسته‌های اصلی تهران هستند و شناسهٔ هر شهر از پنل دیوار است.
    mains = [s for s in load_sources(settings.sources_file) if city_slug(s.url) == "tehran"]
    result = []
    for city in selected_cities(db):
        for main in mains:
            slug = top_slug(main.url)
            result.append(Source(f'{city["slug"]}-{slug}', f'{city["display_name"]} - {main.category}',
                                 city["display_name"], main.category, f'https://divar.ir/s/{city["slug"]}/{slug}'))
    return result


def effective_sources(db: Database, settings: Settings, scope: str = "all") -> list[Source]:
    """منابعی که واقعاً رصد می‌شوند: زیردسته‌های فعال (در صورت وجود) به‌جای دستهٔ اصلی + جستجوهای هدفمند تهران."""
    cfg = db.config()
    include = bool(cfg["include_non_goods"])
    catalog = db.catalog()
    out: list[Source] = []
    for main in load_sources(settings.sources_file) + extra_city_sources(db, settings):
        if not include and top_slug(main.url) in NON_GOODS_SLUGS:
            continue
        kids = [c for c in catalog if c["kind"] == "sub" and c["parent_key"] == main.key]
        enabled = [c for c in kids if c["enabled"]]
        if main.role == "home" and kids:
            # اگر زیردسته‌ای کشف شده، فقط فعال‌ها رصد می‌شوند؛ دستهٔ اصلی با سقف اسکرول پوشش کامل نمی‌دهد
            out += [Source(c["key"], c["name"], c["city"], c["category"], c["url"], "sub", "", int(c["depth"]))
                    for c in enabled]
        else:
            out.append(main)
    for c in catalog:
        if c["kind"] == "targeted" and c["enabled"]:
            out.append(Source(c["key"], c["name"], c["city"], c["category"], c["url"], "targeted", c.get("query") or "", 1))
    if scope in ("home", "compare"):
        out = [s for s in out if s.role == scope]
    return out


def targeted_search_url(city_slug_: str, query: str) -> str:
    return f"https://divar.ir/s/{city_slug_}?q={quote(query)}"


def targeted_rows(queries: list[dict[str, str]], compare_city: str = "تهران", compare_slug: str = "tehran") -> list[dict[str, Any]]:
    rows = []
    for item in queries:
        q = item["query"]
        key = f"{compare_slug}-q-{hashlib.md5(normalize_text(q).encode()).hexdigest()[:10]}"
        rows.append({"key": key, "name": f"{compare_city} - جستجو: {q}", "city": compare_city,
                     "category": item["category"], "url": targeted_search_url(compare_slug, q),
                     "parent_key": None, "depth": 1, "kind": "targeted", "enabled": 1, "query": q})
    return rows
