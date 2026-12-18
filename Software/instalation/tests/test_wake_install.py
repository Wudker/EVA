from pathlib import Path
import subprocess
import unittest


class WakeInstallTests(unittest.TestCase):
    def test_dry_run_only_installs_the_pi5_alarm(self):
        script = Path(__file__).resolve().parents[1] / "install_wake_alarm.sh"
        out = subprocess.run(["bash", str(script), "--dry-run"], capture_output=True,
                             text=True, check=True, timeout=10).stdout
        for expected in ("wake_alarm.py --run", "Restart=on-failure", "UMask=0077",
                         "enable ewa-wake-alarm.service", "restart ewa-wake-alarm.service"):
            self.assertIn(expected, out)
        for unexpected in ("--test", "--login", "nodered", "restart ewa-brain", "Ewa_demo.py"):
            self.assertNotIn(unexpected, out)
