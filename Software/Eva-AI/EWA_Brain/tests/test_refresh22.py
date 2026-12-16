"""OAuth bez kontaktu z Google. Jedno połączenie wyłącznie do lokalnego callbacku."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from io import StringIO
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
import urllib.error
import urllib.parse
import urllib.request

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in [1,4]]
import refresh_token as cli
from modules import calendar_auth as auth
from modules.google_calendar import authorized_call


class TokenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "token.json"
        self.data = {"client_id":"test", "client_secret":"demo", "token":"first", "refresh_token":"renew",
                     "expiry":"2020-01-01T10:00:00Z"}
        self.path.write_text(json.dumps(self.data))
        self.answer = {"access_token":"second", "expires_in":3600}
        self.client = auth.client(self.data)

    def test_existing_refresh_kept_and_rotated(self):
        with patch.object(auth,"exchange",return_value=self.answer) as post:
            self.assertEqual(auth.access(self.path),("second",True))
            self.assertEqual(auth.access(self.path),("second",False))
            post.assert_called_once()
            self.assertEqual(auth.read(self.path)["refresh_token"],"renew")
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            post.return_value = {**self.answer, "refresh_token":"rotated"}
            auth.access(self.path, force=True)
            self.assertEqual(auth.read(self.path)["refresh_token"],"rotated")

    def test_simultaneous_refresh(self):
        with patch.object(auth,"exchange",return_value=self.answer) as post:
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(auth.access, [self.path]*4))
            post.assert_called_once()
            self.assertEqual(sum(fresh for _,fresh in results),1)

    def test_401_retry_once(self):
        self.data["expiry"]=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
        self.path.write_text(json.dumps(self.data))
        operation=Mock(side_effect=[urllib.error.HTTPError("url",401,"",{},None),"ok"])
        with patch.object(auth,"exchange",return_value=self.answer):
            self.assertEqual(authorized_call(self.path, operation),"ok")
            self.assertEqual([x.args[0] for x in operation.call_args_list],["first","second"])

    def test_revoked_does_not_replace_file(self):
        before=self.path.read_bytes()
        with patch("requests.post") as post:
            response=post.return_value.__enter__.return_value
            response.status_code=400
            response.json.return_value={"error":"invalid_grant"}
            with self.assertRaises(auth.LoginRequired):
                auth.access(self.path)
            self.assertEqual(post.call_args.args[0],"https://oauth2.googleapis.com/token")
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.path.read_bytes(),before)

    def test_no_interactive_login_from_daily(self):
        with patch.object(cli, "TOKEN_PATH",self.path),patch.object(cli,"login") as login,\
             patch.object(cli,"access",side_effect=auth.LoginRequired("error")) as access,\
             patch.object(sys,"argv",["refresh_token.py","--daily"]),redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                cli.main()
            self.assertEqual(stopped.exception.code,2)
            access.assert_called_once_with(force=True)
            login.assert_not_called()

    def test_pkce_state_and_loopback(self):
        printed=StringIO()
        ready=threading.Event()
        real=cli.authorization
        query={}
        def capture(*args):
            url=real(*args)
            query.update(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query))
            ready.set()
            return url
        with patch.object(cli,"authorization",side_effect=capture),\
             patch.object(cli,"exchange",return_value={**self.answer,"refresh_token":"brand-new"}) as exchange,\
             redirect_stdout(printed), ThreadPoolExecutor(1) as pool:
            result=pool.submit(cli.login,self.client,0,self.path)
            self.assertTrue(ready.wait(3))
            base=query["redirect_uri"][0]
            self.assertTrue(base.startswith("http://127.0.0.1:"))
            op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with self.assertRaises(urllib.error.HTTPError) as err:
                op.open(base+"?code=no&state=wrong",timeout=3)
            self.assertEqual(err.exception.code,400)
            with op.open(base+"?code=ok&state="+query["state"][0],timeout=3) as reply:
                self.assertEqual(reply.status,200)
            result.result(4)
        verifier=exchange.call_args.args[0]["code_verifier"]
        digest=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(query["code_challenge"],[digest])
        self.assertEqual(query["scope"],[auth.SCOPE])
        self.assertNotIn("demo",printed.getvalue())
        self.assertEqual(auth.read(self.path)["refresh_token"],"brand-new")

class DailyRefresh(unittest.TestCase):
    def test_daily_without_config_skips_browser_and_network(self):
        with tempfile.TemporaryDirectory() as root, patch.object(cli, "TOKEN_PATH", Path(root)/"token.json"), \
                patch.object(cli,"login") as login, patch.object(cli,"access") as access, \
                patch.object(sys,"argv",["refresh_token.py","--daily"]), redirect_stdout(StringIO()):
            cli.main()
            access.assert_not_called()
            login.assert_not_called()

    def test_daily_renews_without_opening_browser(self):
        with tempfile.TemporaryDirectory() as root, patch.object(cli, "TOKEN_PATH", Path(root)/"token.json"), \
                patch.object(cli,"login") as login, patch.object(cli,"access") as access, \
                patch.object(sys,"argv",["refresh_token.py","--daily"]), redirect_stdout(StringIO()):
            cli.TOKEN_PATH.touch()
            cli.main()
            access.assert_called_once_with(force=True)
            login.assert_not_called()
