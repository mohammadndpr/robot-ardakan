from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import Browser, Page, sync_playwright
from rapidfuzz import fuzz

from .config import Settings, Source
from .text import normalize_text, parse_price_toman, parse_relative_publish_label

USER_AGENT = "DivarArdakanMonitor/0.1 (local research; contact: local operator)"
EMPTY_MARKERS = ("موردی یافت نشد", "آگهی‌ای یافت نشد", "نتیجه‌ای پیدا نشد", "آگهی پیدا نشد")


class CollectionError(RuntimeError):
    pass


@dataclass
class CollectedSource:
    listings: list[dict[str, object]]
    empty_result: bool = False
    # True یعنی اسکرول تا پایان فهرست ادامه یافت (نه فقط تا سقف مجاز)؛ فقط آن‌وقت غیبت آگهی معنادار است.
    exhausted: bool = False


def parse_listing_cards(html: str, source: Source) -> list[dict[str, object]]:
    soup = BeautifulSoup(html,"html.parser")
    items: dict[str,dict[str,object]] = {}
    for anchor in soup.select("a[href]"):
        href = str(anchor.get("href",""))
        if not re.search(r"(?:^|/)v/",href):
            continue
        url = urljoin(source.url,href)
        parts = [p for p in urlparse(url).path.split("/") if p]
        try: idx = parts.index("v")
        except ValueError: continue
        ad_parts = parts[idx+1:]
        if not ad_parts: continue
        text = anchor.get_text(" ",strip=True)
        node = anchor.find(["h2","h3"])
        title = node.get_text(" ",strip=True) if node else str(anchor.get("aria-label") or "").strip()
        if not title:
            title = re.split(r"\s+(?:تومان|تومن|ریال|لحظاتی پیش|\d+\s*(?:دقیقه|ساعت|روز) پیش)\b",text,maxsplit=1)[0].strip()
        title, normalized = " ".join(title.split()), normalize_text(title)
        if len(title)<3 or not normalized: continue
        ad_id = ad_parts[-1]
        item = {"ad_id":ad_id,"source_key":source.key,"city":source.city,"category":source.category,
                "title":title[:300],"normalized_title":normalized[:300],"price_toman":parse_price_toman(text),
                "published_label":parse_relative_publish_label(text),"url":url,"cat_depth":source.depth}
        if ad_id not in items or fuzz.ratio(str(items[ad_id]["title"]),title)<100:
            items[ad_id]=item
    return list(items.values())


class PoliteCollector:
    def __init__(self, settings: Settings):
        self.settings=settings
        self._robots:dict[str,RobotFileParser|None]={}
        self._last_request=0.0
        self._http=requests.Session()
        self._http.headers.update({"User-Agent":USER_AGENT})

    def _robots_for(self,url:str)->RobotFileParser:
        parsed=urlparse(url); origin=f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots:
            parser=self._robots[origin]
            if parser is None: raise CollectionError("robots.txt خوانده نشد؛ برای احتیاط منبع رد شد")
            return parser
        parser=RobotFileParser(f"{origin}/robots.txt")
        try:
            response=self._http.get(parser.url,timeout=15); response.raise_for_status(); parser.parse(response.text.splitlines())
        except requests.RequestException as exc:
            self._robots[origin]=None
            raise CollectionError(f"خواندن robots.txt ناموفق بود: {exc}") from exc
        self._robots[origin]=parser
        return parser

    def _throttle(self, interval: float | None = None)->None:
        wait=self.settings.min_request_interval_seconds if interval is None else interval
        delay=wait-(time.monotonic()-self._last_request)
        if delay>0: time.sleep(delay)
        self._last_request=time.monotonic()

    def check_listing_detail(self, url: str) -> tuple[str, int | None]:
        """Only a direct 404/410 confirms an unavailable page; anything else is unknown."""
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.hostname != 'divar.ir':
            return 'unknown', None
        try:
            if self.settings.respect_robots and not self._robots_for(url).can_fetch(USER_AGENT, url):
                return 'unknown', None
            self._throttle()
            response = self._http.get(url, timeout=20, allow_redirects=False)
            if response.status_code in (404, 410): return 'missing', response.status_code
            if response.status_code == 200: return 'available', 200
            return 'unknown', response.status_code
        except (requests.RequestException, CollectionError):
            pass
        return 'unknown', None

    def check_listing(self, url: str) -> str:
        return self.check_listing_detail(url)[0]

    def fetch_pages(self, urls: list[str]) -> dict[str, str | Exception]:
        """بارگذاری ساده چند صفحه (برای کشف دسته‌ها) بدون اسکرول."""
        out: dict[str, str | Exception] = {}
        with sync_playwright() as pw:
            browser = None
            try:
                browser = pw.chromium.launch(headless=self.settings.headless)
                page = browser.new_context(user_agent=USER_AGENT, locale="fa-IR").new_page()
                for url in urls:
                    try:
                        if self.settings.respect_robots and not self._robots_for(url).can_fetch(USER_AGENT, url):
                            raise CollectionError("robots.txt این مسیر را مجاز نمی‌داند")
                        self._throttle()
                        response = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                        if response and response.status >= 400: raise CollectionError(f"HTTP {response.status}")
                        page.wait_for_timeout(1500)
                        out[url] = page.content()
                    except Exception as exc:
                        out[url] = exc
            except Exception as exc:
                for url in urls: out.setdefault(url, CollectionError(f"راه‌اندازی مرورگر ناموفق بود: {exc}"))
            finally:
                if browser: browser.close()
        return out

    def collect(self,sources:list[Source], on_result=None, on_start=None, on_progress=None)->dict[str,CollectedSource|Exception]:
        results={}
        processing=False
        with sync_playwright() as pw:
            browser:Browser|None=None
            try:
                browser=pw.chromium.launch(headless=self.settings.headless)
                context=browser.new_context(user_agent=USER_AGENT,locale="fa-IR",viewport={"width":1365,"height":1800})
                page=context.new_page()
                for source in sources:
                    if on_start is not None: on_start(source)
                    try: results[source.key]=self.collect_source(page,source,lambda count, step: on_progress(source,count,step) if on_progress else None)
                    except Exception as exc: results[source.key]=exc
                    if on_result is not None:
                        processing=True
                        on_result(source, results[source.key])
                        processing=False
                context.close()
            except Exception as exc:
                if processing: raise
                for source in sources:
                    if source.key not in results:
                        results[source.key]=CollectionError(f"راه‌اندازی مرورگر ناموفق بود: {exc}")
                        if on_result is not None: on_result(source,results[source.key])
            finally:
                if browser: browser.close()
        return results

    def collect_source(self,page:Page,source:Source,progress=None)->CollectedSource:
        if self.settings.respect_robots and not self._robots_for(source.url).can_fetch(USER_AGENT,source.url):
            raise CollectionError("robots.txt این مسیر را مجاز نمی‌داند")
        self._throttle()
        try:
            response=page.goto(source.url,wait_until="domcontentloaded",timeout=60_000)
            if response and response.status>=400: raise CollectionError(f"HTTP {response.status}")
            page.wait_for_timeout(1500); html=page.content(); previous=len(parse_listing_cards(html,source)); idle=0
            if progress: progress(previous,0)
            limit=self.settings.max_scrolls if source.role=="home" else self.settings.max_scrolls_compare
            exhausted=False
            for step in range(1,limit+1):
                self._throttle(self.settings.scroll_interval_seconds); page.evaluate("window.scrollTo(0,document.body.scrollHeight)"); page.wait_for_timeout(1000)
                html=page.content(); count=len(parse_listing_cards(html,source)); idle=idle+1 if count<=previous else 0
                if progress: progress(count,step)
                if idle>=2:
                    exhausted=True; break
                previous=count
        except CollectionError: raise
        except Exception as exc: raise CollectionError(f"بارگذاری صفحه ناموفق بود: {exc}") from exc
        listings=parse_listing_cards(html,source)
        if listings: return CollectedSource(listings,exhausted=exhausted)
        body=BeautifulSoup(html,"html.parser").get_text(" ",strip=True)
        if any(marker in body for marker in EMPTY_MARKERS): return CollectedSource([],empty_result=True,exhausted=True)
        raise CollectionError("کارت آگهی پیدا نشد؛ ساختار صفحه تغییر کرده یا دسترسی مسدود است. سابقه حفظ شد.")
