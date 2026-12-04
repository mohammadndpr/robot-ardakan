from __future__ import annotations

import argparse
import json

from .analytics import analysis_snapshot
from .catalog import effective_sources
from .classify import classify_all
from .collector import PoliteCollector
from .config import load_settings
from .database import Database
from .export import export_report
from .service import collect_all, run_daemon, run_discovery, runtime_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="رصد محلی آگهی‌های دیوار")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db", help="ساخت/به‌روزرسانی پایگاه داده")
    collect = commands.add_parser("collect", help="یک دور رصد")
    collect.add_argument("--scope", choices=("home", "compare", "all"), default="all", help="home=اردکان، compare=تهران")
    commands.add_parser("discover", help="کشف زیردسته‌های اردکان")
    commands.add_parser("classify", help="طبقه‌بندی مجدد آگهی‌های ناپدیدشده")
    commands.add_parser("sources", help="فهرست منابعی که رصد می‌شوند")
    commands.add_parser("prune", help="پاک‌سازی تاریخچهٔ قدیمی (حداقل ۶۰ روز نگه داشته می‌شود)")
    commands.add_parser("stats", help="آمار پایگاه داده")
    commands.add_parser("report", help="خروجی تحلیل به‌صورت JSON")
    export = commands.add_parser("export", help="گزارش اکسل")
    export.add_argument("--period", choices=("daily", "weekly", "monthly"), default="daily")
    commands.add_parser("reports", help="گزارش روزانه، هفتگی و ماهانه")
    commands.add_parser("daemon", help="زمان‌بند دائمی (اردکان هر ۲ تا ۴ ساعت، تهران کندتر)")
    args = parser.parse_args()
    cfg = load_settings()
    db = Database(cfg.database_path)
    reports = cfg.database_path.parent / "reports"
    if args.command == "init-db":
        print(f"پایگاه داده آماده است: {cfg.database_path}")
    elif args.command == "collect":
        print(json.dumps(collect_all(db, args.scope), ensure_ascii=False, indent=2))
    elif args.command == "discover":
        print(json.dumps(run_discovery(db), ensure_ascii=False, indent=2))
    elif args.command == "classify":
        print(json.dumps(classify_all(db), ensure_ascii=False))
    elif args.command == "sources":
        for s in effective_sources(db, runtime_settings(db)):
            print(f"{s.role:8} {s.kind:9} {s.name}  {s.url}")
    elif args.command == "prune":
        print(db.prune(float(db.config()["retention_days"])))
    elif args.command == "stats":
        print(json.dumps(db.storage_stats(), ensure_ascii=False, indent=2))
    elif args.command == "report":
        snap = analysis_snapshot(db)
        snap.pop("listings", None)
        print(json.dumps(snap, ensure_ascii=False, indent=2, default=str))
    elif args.command == "export":
        print(export_report(db, reports, args.period))
    elif args.command == "reports":
        for period in ("daily", "weekly", "monthly"):
            print(export_report(db, reports, period))
    elif args.command == "daemon":
        run_daemon(db)


if __name__ == "__main__":
    main()
