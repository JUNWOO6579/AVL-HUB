import http.client
import http.server
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import accounts as a  # noqa: E402

PW = "correct horse"


class StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = a.AccountStore(os.path.join(tmp.name, "data"))

    def signup(self, uid="admin", code=None, **kw):
        return self.store.signup(uid, PW, code or self.store.join_code(), **kw)


class StoreTests(StoreCase):
    def test_signup_then_login(self):
        self.assertFalse(self.store.has_users())
        self.assertEqual(self.store.session_user(self.signup("  Admin ")), "admin")
        self.assertEqual(self.store.session_user(self.store.login("ADMIN", PW)), "admin")
        for uid, pw in (("admin", "1234"), ("nobody", PW), ("admin", None)):
            with self.assertRaises(a.AuthError):
                self.store.login(uid, pw)

    def test_code_required_and_forgiving_about_format(self):
        for bad in ("", "WRONG-123", None):
            with self.assertRaises(a.AuthError):
                self.store.signup("admin", PW, bad)
        self.assertFalse(self.store.has_users())
        self.signup(code=self.store.join_code().replace("-", " ").lower())
        self.assertTrue(self.store.has_users())

    def test_rejects_bad_id_short_pw_duplicate(self):
        code = self.store.join_code()
        for uid, pw in (("a", PW), ("<b>x</b>", PW), ("admin", "1234567"), ("admin", 12345678)):
            with self.assertRaises(a.AuthError):
                self.store.signup(uid, pw, code)
        self.signup("홍길동")
        with self.assertRaises(a.AuthError):
            self.signup("홍길동")

    def test_file_is_private_and_has_no_secrets(self):
        token = self.signup()
        self.assertEqual(stat.S_IMODE(os.stat(self.store.path).st_mode), 0o600)
        with open(self.store.path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn(PW, raw)
        self.assertNotIn(token, raw)

    def test_renewed_code_replaces_old(self):
        old = self.store.join_code()
        self.assertNotEqual(self.store.renew_code(), old)
        with self.assertRaises(a.AuthError):
            self.signup(code=old)

    def test_logout_remove_and_password_reset_end_sessions(self):
        t1, t2 = self.signup("one"), self.signup("two")
        t3 = self.store.login("one", PW)
        self.store.logout(t1)
        self.assertIsNone(self.store.session_user(t1))
        self.assertEqual(self.store.session_user(t3), "one")
        with self.assertRaises(a.AuthError):
            self.store.remove("one", by="one")
        self.store.remove("two", by="one")
        self.assertIsNone(self.store.session_user(t2))
        # 명령줄(다른 프로세스)에서 바꿔도 실행 중인 서버에 바로 반영
        a.AccountStore(self.store.dir).set_password("one", "new password")
        self.assertIsNone(self.store.session_user(t3))
        self.store.login("one", "new password")

    def test_idle_session_expires_and_use_extends(self):
        token, now = self.signup(), time.time()
        with mock.patch.object(a.time, "time", return_value=now + a.IDLE_SEC - 60):
            self.assertEqual(self.store.session_user(token), "admin")
        with mock.patch.object(a.time, "time", return_value=now + a.IDLE_SEC + 60):
            self.assertEqual(self.store.session_user(token), "admin")
        with mock.patch.object(a.time, "time", return_value=now + 2 * a.IDLE_SEC):
            self.assertIsNone(self.store.session_user(token))

    def test_lockout_per_ip(self):
        self.signup()
        for _ in range(a.MAX_TRIES):
            with self.assertRaises(a.AuthError):
                self.store.signup("other", PW, "WRONG", ip="10.0.0.9")
        with self.assertRaises(a.AuthError) as cm:
            self.store.login("admin", PW, ip="10.0.0.9")
        self.assertEqual(cm.exception.status, 429)
        self.store.login("admin", PW, ip="10.0.0.8")

    def test_damaged_file_is_not_overwritten(self):
        self.signup()
        with open(self.store.path, "w") as f:
            f.write("{broken")
        for call in (self.store.has_users, self.store.renew_code):
            with self.assertRaises(a.AuthError):
                call()
        with open(self.store.path) as f:
            self.assertEqual(f.read(), "{broken")


class HttpTests(StoreCase):
    def setUp(self):
        super().setUp()
        handler = type("H", (a.AuthApiMixin, http.server.BaseHTTPRequestHandler),
                       {"store": self.store, "log_message": lambda *_: None})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_port

    def post(self, action, body=None, cookie="", ctype="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", f"/api/auth/{action}", json.dumps(body if body is not None else {}),
                     {"Content-Type": ctype, "Cookie": cookie})
        res = conn.getresponse()
        return res.status, json.loads(res.read()), res.getheader("Set-Cookie")

    def test_flow(self):
        self.assertEqual(self.post("state")[1], {"user": None, "has_users": False})
        status, _, cookie = self.post("signup", {"id": "admin", "pw": PW, "code": self.store.join_code()})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        cookie = "other={bad; " + cookie.split(";")[0]
        self.assertEqual(self.post("state", cookie=cookie)[1]["user"], "admin")
        self.assertEqual(self.post("members", cookie=cookie)[1]["code"], self.store.join_code())
        self.post("logout", cookie=cookie)
        self.assertIsNone(self.post("state", cookie=cookie)[1]["user"])

    def test_login_required_for_account_management(self):
        code = self.store.join_code()
        for action in ("members", "new-code", "remove"):
            status, body, _ = self.post(action, {"id": "admin"})
            self.assertEqual(status, 401)
            self.assertNotIn(code, json.dumps(body))
        self.assertEqual(self.store.join_code(), code)

    def test_bad_requests(self):
        self.assertEqual(self.post("login", ctype="text/plain")[0], 415)
        self.assertEqual(self.post("login", [])[0], 400)
        self.assertEqual(self.post("login", {"id": "x" * 5000})[0], 413)
        self.assertEqual(self.post("login", {"id": {}, "pw": []})[0], 401)


class WebSocketAuthTests(StoreCase):
    def allowed(self, ip="10.0.0.5", path="/", cookie=None, hub_token=""):
        import server
        headers = SimpleNamespace(get_all=lambda _: [cookie] if cookie else [])
        ws = SimpleNamespace(remote_address=(ip, 1), request=SimpleNamespace(path=path, headers=headers))
        with mock.patch.object(server, "ACCOUNTS", self.store), mock.patch.object(server, "AUTH_TOKEN", hub_token):
            return server._is_authorized(ws)

    def test_who_can_connect(self):
        token = self.signup()
        self.assertFalse(self.allowed())
        self.assertFalse(self.allowed(path="/?token="))
        self.assertFalse(self.allowed(cookie="avl_session=nope"))
        self.assertTrue(self.allowed(cookie=f"avl_session={token}"))
        self.assertTrue(self.allowed(ip="127.0.0.1"))
        self.assertTrue(self.allowed(path="/?token=abc", hub_token="abc"))
        self.assertFalse(self.allowed(path="/?token=한글", hub_token="abc"))
        self.store.logout(token)
        self.assertFalse(self.allowed(cookie=f"avl_session={token}"))


if __name__ == "__main__":
    unittest.main()
