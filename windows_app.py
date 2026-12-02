"""Windows desktop launcher for the local web dashboard."""
import ctypes
import os
import sys
import threading
import traceback
import time
import webbrowser
from pathlib import Path


def message(text, title='Divar Ardakan'):
    ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    from divar_watch.trial import trial_status
    try:
        valid, expires = trial_status()
    except Exception:
        message('بررسی لایسنس ناموفق بود. لطفاً ساعت و تاریخ ویندوز را بررسی کنید.')
        return 1
    if not valid:
        message('مهلت نسخه آزمایشی دو روزه به پایان رسیده است.')
        return 1
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    data = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'DivarArdakan'
    data.mkdir(parents=True, exist_ok=True)
    os.environ['DATABASE_PATH'] = str(data / 'divar_watch.sqlite3')
    os.environ['SOURCES_FILE'] = str(root / 'sources.toml')
    os.environ['PLAYWRIGHT_BROWSERS_PATH'] = str(root / 'browsers')
    os.environ['DIVAR_TRIAL'] = '1'
    if '--check-divar' in sys.argv:
        from divar_watch.collector import CollectedSource, PoliteCollector
        from divar_watch.config import load_settings, load_sources
        source = next(s for s in load_sources() if s.key == 'ardakan-electronic-devices')
        result = PoliteCollector(load_settings()).collect([source])[source.key]
        if not isinstance(result, CollectedSource) or not result.listings:
            print('Live check failed:', result, flush=True)
            return 1
        print('Live check succeeded:', len(result.listings), 'listings', flush=True)
        return 0
    import uvicorn
    from divar_watch.web import app
    from divar_watch.service import run_daemon
    from divar_watch.database import Database
    from divar_watch.config import load_settings
    print('Divar Ardakan trial. Keep this window open. Press Ctrl+C to exit.', flush=True)
    print('Dashboard: http://127.0.0.1:8765', flush=True)
    print('Trial expires (UTC):', expires.isoformat(), flush=True)
    threading.Thread(target=run_daemon, args=(Database(load_settings().database_path),), daemon=True).start()
    threading.Timer(3.0, lambda: webbrowser.open('http://127.0.0.1:8765')).start()
    uvicorn.run(app, host='127.0.0.1', port=8765, log_level='warning')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except SystemExit as exc:
        if exc.code in (None, 0):
            raise
        print(f"Application stopped with exit code {exc.code}. The port may be in use.", flush=True)
        if '--check-divar' not in sys.argv:
            message('برنامه اجرا نشد. ممکن است پورت ۸۷۶۵ در حال استفاده باشد. برای دیدن خطا فایل Diagnose.cmd را اجرا کنید.')
        raise
    except Exception:
        details = traceback.format_exc()
        print(details, flush=True)
        try:
            log_dir = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'DivarArdakan'
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / 'startup-error.log').write_text(details, encoding='utf-8')
            if '--check-divar' not in sys.argv:
                message('اجرای برنامه ناموفق بود. فایل خطا در این مسیر ذخیره شد:\n' + str(log_dir / 'startup-error.log'))
        except Exception:
            pass
        sys.exit(1)
