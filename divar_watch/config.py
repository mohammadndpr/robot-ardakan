from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def city_role(city: str) -> str:
    """home = شهر مبدأ تحلیل (اردکان)؛ compare = شهر مقایسه (تهران)."""
    c = (city or "").lower()
    return "home" if ("اردکان" in c or "ardakan" in c) else "compare"


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    city: str
    category: str
    url: str
    kind: str = "main"      # main | sub | targeted
    query: str = ""
    depth: int = 0

    @property
    def role(self) -> str:
        """home = شهر مبدأ تحلیل (اردکان)؛ compare = شهر مقایسه (تهران)."""
        return city_role(self.city)


@dataclass(frozen=True)
class Settings:
    database_path: Path
    sources_file: Path
    min_request_interval_seconds: float = 5.0
    max_scrolls: int = 25
    max_scrolls_compare: int = 8
    scroll_interval_seconds: float = 3.0
    headless: bool = True
    respect_robots: bool = True
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8765


def _path(env_name: str, default: str) -> Path:
    value = Path(os.getenv(env_name, default)).expanduser()
    return value if value.is_absolute() else ROOT / value


def load_settings() -> Settings:
    return Settings(
        database_path=_path("DATABASE_PATH", "data/divar_watch.sqlite3"),
        sources_file=_path("SOURCES_FILE", "sources.toml"),
        min_request_interval_seconds=max(1.0, float(os.getenv("MIN_REQUEST_INTERVAL_SECONDS", "5"))),
        max_scrolls=max(0, min(40, int(os.getenv("MAX_SCROLLS", "25")))),
        headless=os.getenv("HEADLESS", "true").strip().lower() not in {"0", "false", "no"},
        respect_robots=os.getenv("RESPECT_ROBOTS", "true").strip().lower() not in {"0", "false", "no"},
        dashboard_host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
        dashboard_port=int(os.getenv("DASHBOARD_PORT", "8765")),
    )


def load_sources(path: Path | None = None) -> list[Source]:
    source_path = path or load_settings().sources_file
    with source_path.open("rb") as handle:
        raw = tomllib.load(handle)
    result: list[Source] = []
    keys: set[str] = set()
    for index, row in enumerate(raw.get("sources", []), start=1):
        key = str(row.get("key", "")).strip()
        city = str(row.get("city", "")).strip()
        category = str(row.get("category", "")).strip()
        url = str(row.get("url", "")).strip()
        name = str(row.get("name", f"{city} - {category}")).strip()
        if not key or not city or not category or not url.startswith("https://"):
            raise ValueError(f"منبع {index}: key/city/category و نشانی HTTPS لازم است")
        if key in keys:
            raise ValueError(f"کلید منبع تکراری است: {key}")
        keys.add(key)
        result.append(Source(key, name, city, category, url))
    if not result:
        raise ValueError(f"هیچ منبعی در {source_path} تعریف نشده است")
    return result


# ---------------------------------------------------------------------------
# تنظیمات قابل ویرایش از داشبورد (در جدول app_settings ذخیره می‌شوند)
# ---------------------------------------------------------------------------
NON_GOODS_SLUGS = ("real-estate", "services", "jobs", "social-services")

# (پیش‌فرض، حداقل، حداکثر)
APP_LIMITS: dict[str, tuple[float, float, float]] = {
    "home_interval_hours": (3, 1, 24),
    "compare_interval_hours": (12, 2, 168),
    "min_request_interval_seconds": (5, 1, 300),
    "scroll_interval_seconds": (3, 1, 60),
    "max_scrolls_home": (25, 1, 40),
    "max_scrolls_compare": (8, 1, 30),
    "max_checks_per_source": (60, 0, 300),
    "ad_lifetime_days": (30, 7, 90),
    "retention_days": (90, 60, 365),          # حداقل ۶۰ روز طبق نیاز پروژه
    "repost_window_days": (7, 1, 30),
    "target_margin_percent": (15, 0, 80),
    "overhead_percent": (5, 0, 50),
    "targeted_queries": (40, 0, 200),
    "discover_every_days": (7, 1, 60),
    "weight_speed": (0.30, 0, 1),
    "weight_demand": (0.25, 0, 1),
    "weight_margin": (0.25, 0, 1),
    "weight_competition": (0.10, 0, 1),
    "weight_profit": (0.10, 0, 1),
}
APP_DEFAULTS: dict[str, object] = {k: v[0] for k, v in APP_LIMITS.items()}
APP_DEFAULTS["include_non_goods"] = False


def load_app_config(raw: dict[str, str] | None) -> dict[str, object]:
    """مقادیر ذخیره‌شده را با پیش‌فرض‌ها ادغام و در بازهٔ مجاز نگه می‌دارد."""
    import json
    values = dict(APP_DEFAULTS)
    for key, text in (raw or {}).items():
        if key not in APP_LIMITS and key != "include_non_goods":
            continue
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            continue
        if key == "include_non_goods":
            values[key] = bool(value)
            continue
        try:
            _, low, high = APP_LIMITS[key]
            values[key] = min(high, max(low, float(value)))
        except (TypeError, ValueError):
            continue
    return values
