"""A simple offline two-day evaluation period, stored per Windows user."""
from datetime import datetime, timedelta, timezone

TRIAL_LENGTH = timedelta(days=2)
REGISTRY_PATH = r'Software\DivarArdakan\Evaluation'


def trial_status(now=None):
    import winreg
    now = now or datetime.now(timezone.utc)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH) as key:
        try:
            raw, _ = winreg.QueryValueEx(key, 'StartedUTC')
            last_raw, _ = winreg.QueryValueEx(key, 'LastSeenUTC')
            started = datetime.fromisoformat(raw)
            last = datetime.fromisoformat(last_raw)
            if started.tzinfo is None or last.tzinfo is None or now < last - timedelta(minutes=5):
                raise ValueError('ساعت سیستم نامعتبر است')
        except FileNotFoundError:
            started = now
            winreg.SetValueEx(key, 'StartedUTC', 0, winreg.REG_SZ, started.isoformat())
        expires = started + TRIAL_LENGTH
        if now >= expires:
            return False, expires
        winreg.SetValueEx(key, 'LastSeenUTC', 0, winreg.REG_SZ, now.isoformat())
        return True, expires
