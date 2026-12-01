from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    city: str
    category: str
    url: str


@dataclass(frozen=True)
class Settings:
    database_path: Path
    sources_file: Path
    min_request_interval_seconds: float = 5.0
    max_scrolls: int = 10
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
        max_scrolls=max(0, min(30, int(os.getenv("MAX_SCROLLS", "10")))),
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
