from __future__ import annotations

import argparse
import json

from .analytics import analysis_snapshot
from .config import load_settings
from .database import Database
from .export import export_xlsx
from .service import collect_all,run_daemon


def main()->None:
    parser=argparse.ArgumentParser(description="رصد محلی آگهی‌های دیوار")
    commands=parser.add_subparsers(dest="command",required=True)
    commands.add_parser("init-db"); commands.add_parser("collect"); commands.add_parser("report")
    export=commands.add_parser("export"); export.add_argument("--period",choices=("daily","weekly","monthly"),default="daily")
    commands.add_parser("reports"); commands.add_parser("daemon")
    args=parser.parse_args(); cfg=load_settings(); db=Database(cfg.database_path)
    if args.command=="init-db": print(f"پایگاه داده آماده است: {cfg.database_path}")
    elif args.command=="collect": print(json.dumps(collect_all(db),ensure_ascii=False,indent=2))
    elif args.command=="report": print(json.dumps(analysis_snapshot(db),ensure_ascii=False,indent=2))
    elif args.command=="export": print(export_xlsx(db,cfg.database_path.parent/"reports",args.period))
    elif args.command=="reports":
        for period in ("daily","weekly","monthly"): print(export_xlsx(db,cfg.database_path.parent/"reports",period))
    elif args.command=="daemon": run_daemon(db)


if __name__=="__main__": main()
