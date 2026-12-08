import http.client
import io
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

INSTALL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(INSTALL / "recovery"), str(INSTALL)]

import app_files
import pi3_boot
import smartroom_ip as lan
import state
import system_state
import wifi_nm as nm
import wifi_peer
import wifi_portal as portal


class RecoveryTests(unittest.TestCase):
    def test_plans_for_both_roles(self):
        for role, expected in (("pi3", ["mosquitto", "10.77.77.2", "ewa-wifi-peer.socket"]),
                               ("pi5", ["ewa-wifi.service", "10.77.77.1", "ewa-start.socket"])):
            result = subprocess.run(["bash", INSTALL / "recovery.sh", role, "--dry-run"], check=True,
                                    capture_output=True, text=True)
            for value in expected:
                self.assertIn(value, result.stdout)
        for script in (INSTALL / "recovery").glob("*.sh"):
            subprocess.run(["bash", "-n", script], check=True)

    def test_boot_is_idempotent_and_preserves_conditional_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.txt"
            before = "# user\n[cm4]\ndtoverlay=dwc2,dr_mode=host\n"
            path.write_text(before)
            pi3_boot.add_overlays(path, ["dtoverlay=dwc2,dr_mode=peripheral"])
            once = path.read_bytes()
            pi3_boot.add_overlays(path, ["dtoverlay=dwc2,dr_mode=peripheral"])
            self.assertEqual(path.read_bytes(), once)
            self.assertTrue(path.read_text().startswith(before))
            self.assertEqual((path.parent / "config.txt.before-ewa").read_text(), before)

    def test_migration_prefers_new_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            software = root / "Software"
            for name in app_files.FILES["pi3"]:
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b"previous")
            dest = software / app_files.HAND / "api.key"
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"current")
            app_files.migrate("pi3", software)
            app_files.migrate("pi3", software)
            self.assertEqual(dest.read_bytes(), b"current")
            self.assertEqual((dest.parent / "audio.local.json").read_bytes(), b"previous")
            self.assertEqual((root / app_files.HAND / "audio.local.json").read_bytes(), b"previous")

    def test_model_export_matches_exact_base_blob(self):
        blob = b"/models/blobs/sha256-" + b"1" * 64
        export = b"FROM " + blob + b"\nSYSTEM custom\n"
        with patch.object(state.subprocess, "run", side_effect=[
                Mock(stdout=b"NAME ID\newa:latest 1\nqwen2:3b 2"),
                Mock(returncode=0, stdout=b"FROM " + blob + b"\n")]):
            self.assertEqual(state.portable_model(export), b"FROM qwen2:3b\nSYSTEM custom\n")

    def test_home_ip_only_on_suitable_networks(self):
        home = [{"local": "192.168.0.52", "prefixlen": 24, "label": "wlan0"}]
        other = [{"local": "192.168.1.10", "prefixlen": 24, "label": "wlan0"}]
        alias = [{"local": "192.168.0.34", "prefixlen": 24, "label": lan.LABEL}]
        self.assertEqual(lan.decision(home, b"home", []), "probe")
        self.assertEqual(lan.decision(home + alias, b"home", [b"home"]), "present")
        self.assertEqual(lan.decision(other + alias, b"home", [b"home"]), "remove")
        self.assertEqual(lan.decision(other, b"new", [], True), "skip")
        self.assertEqual(lan.decision(home, b"guest", [b"home"]), "skip")
        self.assertEqual(lan.decision(home, b"new", [b"home"], True), "probe")

    def test_occupied_ip_preserves_dhcp_and_does_not_enrol(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lan, "HOME_SSID", Path(tmp) / "home"), \
                patch.object(Path, "exists", autospec=True, side_effect=lambda p: p != lan.HOME_SSID), \
                patch.dict(os.environ, {"CONNECTION_UUID": "test"}), \
                patch.object(lan.subprocess, "check_output", side_effect=[
                    b'[{"addr_info":[{"local":"192.168.0.6","prefixlen":24}]}]', b"home\n"]), \
                patch.object(lan.subprocess, "run", return_value=Mock(returncode=1)) as call:
            lan.main(["wlan0", "up"])
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[0][0], "arping")

    def test_system_archive_only_accepts_role_paths_and_regular_files(self):
        self.assertEqual(system_state.destination("pi3", "mixer.state")[1], "root")
        for path in ("../escape", "/etc/shadow", "broker/../else", "unlisted"):
            with self.assertRaises(ValueError):
                system_state.destination("pi3", path)
        with self.assertRaises(ValueError):
            system_state.destination("pi5", "broker/mosquitto.conf")
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as archive:
            link = zipfile.ZipInfo("wifi/test.nmconnection")
            link.external_attr = 0o120777 << 16
            archive.writestr(link, "/etc/shadow")
        with self.assertRaises(ValueError):
            system_state.unpack(bad)


class WifiTests(unittest.TestCase):
    def test_utf8_ssid_and_password(self):
        nm.validate("Biuro & łódź", "z&= test123")
        for ssid, password in (("", "abcdefgh"), ("ą" * 17, "abcdefgh"), (nm.AP_NAME, "abcdefgh"),
                               ("router", "short"), ("router", "abcdefg\n"), ("router", "x" * 64)):
            with self.assertRaises(ValueError):
                nm.validate(ssid, password)

    def test_password_trial_only_commits_verified_profile(self):
        wifi = nm.Wifi.__new__(nm.Wifi)
        wifi.dbus = Mock(Boolean=bool, Int32=int, ByteArray=bytes, DBusException=RuntimeError)
        wifi.settings = Mock()
        wifi.settings.AddConnectionUnsaved.return_value = "/trial"
        wifi.settings.ListConnections.return_value = ["/trial"]
        wifi.iface = Mock()
        wifi.device = Mock(return_value="/wlan0")
        wifi.manager = Mock()
        wifi.delete = Mock()
        with patch.object(nm.uuid, "uuid4", return_value="new"):
            wifi.activate = Mock(side_effect=RuntimeError())
            wifi.active = Mock(return_value=("old", "10.1.1.2", True))
            with self.assertRaises(RuntimeError):
                wifi.trial("x", "correct12")
            wifi.delete.assert_called_once_with("/trial")
            wifi.iface.return_value.Update.assert_not_called()
            wifi.manager.ActivateConnection.assert_called_once()
            wifi.activate = Mock()
            wifi.active = Mock(side_effect=[("old", "1.1.1.2", True), ("other", "1.1.1.2", True)])
            with self.assertRaises(RuntimeError):
                wifi.trial("x", "correct12")
            wifi.iface.return_value.Update.assert_not_called()
            wifi.active = Mock(side_effect=[("", "", False), ("new", "10.1.1.2", True)])
            self.assertEqual(wifi.trial("x", "correct12"), ("new", "10.1.1.2"))
            saved = wifi.iface.return_value.Update.call_args.args[0]
            self.assertTrue(saved["connection"]["autoconnect"])

    def test_wrong_password_keeps_phone_connected(self):
        wifi, page = Mock(), portal.Page()
        with patch.object(portal, "provision", return_value="rejected"):
            self.assertFalse(portal.provision_both(wifi, page, "dom", "wrongpass"))
        wifi.trial.assert_not_called()
        self.assertFalse(page.busy)
        self.assertTrue(page.allow_local)

    def test_standalone_fallback_success_failure_and_retry(self):
        wifi, page = Mock(), portal.Page()
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "pending"
            key = Path(tmp) / "pass"
            key.write_text("test-pass")
            with patch.object(portal, "PENDING", pending), patch.object(portal, "AP_PASSWORD", key), \
                    patch.object(portal.time, "sleep"), patch.object(portal, "provision", return_value="unavailable"):
                wifi.trial.side_effect = RuntimeError()
                self.assertFalse(portal.provision_both(wifi, page, "dom", "wrongpass"))
                wifi.hotspot.assert_called_once_with("test-pass")
                self.assertFalse(pending.exists())
                wifi.trial.side_effect = None
                wifi.trial.return_value = ("current-uuid", "10.1.1.3")
                self.assertTrue(portal.provision_both(wifi, page, "dom", "correctpw"))
                self.assertEqual(pending.read_text(), "current-uuid")
                wifi.credentials.return_value = ("dom", "correctpw")
                wifi.active.return_value = ("current-uuid", "10.1.1.3", True)
                with patch.object(portal, "provision", return_value="ok") as resend:
                    portal.retry_peer(wifi)
                    resend.assert_called_once_with("dom", "correctpw")
                self.assertFalse(pending.exists())

    def test_offline_timer_resets_only_for_working_wifi(self):
        wifi = Mock()
        clock = [0]
        def connected(_):
            return clock[0] == 550
        def tick(_):
            clock[0] += 5
        with patch.object(portal, "Wifi", return_value=wifi), patch.object(portal, "connected", connected), \
                patch.object(portal.time, "monotonic", lambda: clock[0]), patch.object(portal.time, "sleep", tick), \
                patch.object(portal, "retry_peer"), patch.object(portal, "portal", side_effect=StopIteration):
            wifi.active.return_value = ("", "", False)
            with self.assertRaises(StopIteration):
                portal.run()
        self.assertEqual(clock[0], 1150)

    def test_local_http_form_rejects_bad_token_and_handles_escaped_fields(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), portal.Handler) as server:
            server.page = portal.Page()
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                def post(token):
                    client = http.client.HTTPConnection(*server.server_address, timeout=3)
                    params = urlencode({"token": token, "ssid": "Wi-Fi & dom", "password": "haslo &= 123"})
                    client.request("POST", "/join", params, {"Host": nm.AP_IP,
                                   "Content-Type": "application/x-www-form-urlencoded"})
                    response = client.getresponse()
                    body = response.read()
                    client.close()
                    return response.status, body
                self.assertEqual(post("wrong")[0], 403)
                status, body = post(server.page.token)
                self.assertEqual(status, 202)
                self.assertNotIn(b"haslo", body)
                self.assertEqual(server.page.requests.get_nowait(), ("Wi-Fi & dom", "haslo &= 123", False))
            finally:
                server.shutdown()
                thread.join()

    def test_usb_encrypted_exchange_and_pair_mismatch(self):
        try:
            from cryptography.fernet import InvalidToken
        except ImportError:
            self.skipTest("python3-cryptography")
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "key"
            key.write_bytes(b"A" * 44)
            with patch.object(wifi_peer, "PAIR_KEY", key):
                first = wifi_peer.cipher()
                key.write_bytes(b"B" * 44)
                second = wifi_peer.cipher()
            data = io.BytesIO()
            wifi_peer.send(data, first, ["nonce", "guest", "secret123"])
            self.assertNotIn(b"secret123", data.getvalue())
            data.seek(0)
            self.assertEqual(wifi_peer.receive(data, first), ["nonce", "guest", "secret123"])
            data.seek(0)
            with self.assertRaises(InvalidToken):
                wifi_peer.receive(data, second)


if __name__ == "__main__":
    unittest.main()
