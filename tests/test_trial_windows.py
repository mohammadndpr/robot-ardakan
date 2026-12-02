import sys
import unittest
from datetime import datetime, timedelta, timezone


@unittest.skipUnless(sys.platform == 'win32', 'Windows registry test')
class TrialTests(unittest.TestCase):
    def test_trial_expiry_and_rollback(self):
        import uuid
        import winreg
        from divar_watch import trial
        original = trial.REGISTRY_PATH
        trial.REGISTRY_PATH = r'Software\DivarArdakan\Test-' + uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        try:
            self.assertTrue(trial.trial_status(now)[0])
            self.assertTrue(trial.trial_status(now + timedelta(hours=47))[0])
            self.assertFalse(trial.trial_status(now + timedelta(hours=48))[0])
            with self.assertRaises(ValueError):
                trial.trial_status(now)
        finally:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, trial.REGISTRY_PATH)
            trial.REGISTRY_PATH = original
