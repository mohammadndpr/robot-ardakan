# رصد و تحلیل آگهی‌های دیوار اردکان

سامانهٔ محلی Python 3.12 برای ثبت تاریخچهٔ آگهی‌های عمومی از منابعی که در `sources.toml` تعریف می‌کنید. پروژه شامل Playwright، Requests، BeautifulSoup، SQLite، تحلیل Pandas/NumPy، داشبورد فارسی و گزارش Excel است.

## نصب و اجرا

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
playwright install chromium
cp .env.example .env
set -a; . ./.env; set +a
python -m divar_watch.cli init-db
python -m divar_watch.cli collect
uvicorn divar_watch.web:app --host "$DASHBOARD_HOST" --port "$DASHBOARD_PORT"
```

داشبورد به‌طور پیش‌فرض در `http://127.0.0.1:8765` اجرا می‌شود. برای زمان‌بندی پیوسته `python -m divar_watch.cli daemon` یا نمونهٔ cron در `deploy/divar-watch.cron` را اجرا کنید. گزارش‌های Excel با فرمان `python -m divar_watch.cli reports` در `data/reports/` ساخته می‌شوند.

## منابع

`sources.toml` مسیرهای نمونه برای موبایل، لوازم خانگی، ابزار، خودرو، کشاورزی و سایر کالاها را در اردکان و تهران دارد. پیش از اجرا، URLها را با مسیرهای عمومی فعلی دیوار تطبیق دهید؛ نام دسته‌ها و مسیر شهر ممکن است تغییر کرده باشد. برای هر منبع، `key` باید یکتا باشد.

متغیرهای محیطی اصلی: `DATABASE_PATH`، `SOURCES_FILE`، `MIN_REQUEST_INTERVAL_SECONDS`، `MAX_SCROLLS`، `HEADLESS`، `RESPECT_ROBOTS`، `DASHBOARD_HOST` و `DASHBOARD_PORT`.

## تست

```bash
python -m unittest discover -s tests -v
```

تست‌ها از HTML و دادهٔ محلی استفاده می‌کنند و به دیوار وصل نمی‌شوند.

## محدودیت‌ها

- برنامه `robots.txt` را رعایت می‌کند، نرخ درخواست را محدود می‌سازد و کپچا یا کنترل دسترسی را دور نمی‌زند. اگر robots.txt قابل خواندن نباشد یا مسیری مجاز نباشد، منبع رد می‌شود. اسکن ناموفق سوابق قبلی را ناپدیدشده علامت نمی‌زند.
- ناپدیدشدن آگهی فروش قطعی را اثبات نمی‌کند؛ ممکن است حذف یا انقضا باشد. مدت از اولین مشاهده تا اسکن موفق بعدی برآورد می‌شود، پس دقت زمانی به فاصلهٔ اسکن محدود است.
- صفحه‌بندی سایت ممکن است پوشش همهٔ آگهی‌ها را محدود کند. اختلاف قیمت تهران و اردکان هزینهٔ حمل، کارمزد و وضعیت کالا را حساب نمی‌کند.
- داشبورد بدون احراز هویت و به‌طور پیش‌فرض فقط روی localhost است؛ بدون افزودن احراز هویت و HTTPS آن را عمومی نکنید.
