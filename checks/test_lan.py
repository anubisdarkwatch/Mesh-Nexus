import http.client
import json
import re
import threading
import unittest

from lan_auth import LanAuth, allowed_host, resolve_lan_pin
from nexus import Nexus, create_server


def _sim_cfg():
    return {
        "MT": {"port": "SIM-MT", "channel": 0, "transport": "usb", "address": "", "host": "", "tcp_port": 4403},
        "MC": {"port": "SIM-MC", "channel": 0, "transport": "usb", "address": "", "host": "", "tcp_port": 5000},
        "relay_interval_seconds": 5,
    }


class LanUnitTests(unittest.TestCase):
    def test_allowed_host_local_mode(self):
        self.assertTrue(allowed_host("127.0.0.1:8765", 8765, lan=False))
        self.assertFalse(allowed_host("192.168.1.20:8765", 8765, lan=False))
        self.assertFalse(allowed_host("localhost:8765", 8765, lan=False))
        self.assertFalse(allowed_host("evil.com:8765", 8765, lan=False))

    def test_allowed_host_lan_mode(self):
        for ok in (
            "127.0.0.1:8765",
            "localhost:8765",
            "192.168.1.42:8765",
            "10.0.0.15:8765",
            "172.16.5.9:8765",
            "169.254.10.2:8765",
            "gateway-pc.local:8765",
        ):
            self.assertTrue(
                allowed_host(ok, 8765, lan=True, local_names=("gateway-pc.local",)),
                f"Expected {ok} to be allowed",
            )
        for bad in (
            "",
            "8.8.8.8:8765",
            "0.0.0.0:8765",
            "evil.com:8765",
            "192.168.1.42:9999",
            "192.168.1.42",
            "192.168.1.42:8765 extra",
        ):
            self.assertFalse(
                allowed_host(bad, 8765, lan=True, local_names=("gateway-pc.local",)),
                f"Expected {bad} to be rejected",
            )

    def test_pin_resolution_and_formatting(self):
        generated = resolve_lan_pin(None)
        self.assertEqual(len(generated), 6)
        self.assertTrue(generated.isdecimal())
        self.assertEqual(resolve_lan_pin(" 123-456 "), "123456")
        with self.assertRaises(ValueError):
            resolve_lan_pin("12345")

    def test_pin_auth_and_rate_limit(self):
        auth = LanAuth(pin="482-917", max_failures=3, lockout_seconds=30.0)
        self.assertEqual(auth.display_pin, "482-917")

        ok, status, _, tok = auth.login("000000", "192.168.1.9", now=100.0)
        self.assertFalse(ok)
        self.assertEqual(status, 401)
        self.assertIsNone(tok)

        ok, status, _, _ = auth.login("111111", "192.168.1.9", now=101.0)
        self.assertFalse(ok)
        self.assertEqual(status, 401)

        ok, status, body, _ = auth.login("222222", "192.168.1.9", now=102.0)
        self.assertFalse(ok)
        self.assertEqual(status, 429)
        self.assertIn("retry_after", body)

        # Even correct PIN is rejected during lockout window
        ok, status, _, _ = auth.login("482917", "192.168.1.9", now=110.0)
        self.assertFalse(ok)
        self.assertEqual(status, 429)

        # Another IP is unaffected
        ok, status, _, tok = auth.login("482-917", "192.168.1.10", now=110.0)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertTrue(auth.is_authenticated(f"nexus_session={tok}"))
        self.assertTrue(auth.logout(f"nexus_session={tok}"))
        self.assertFalse(auth.is_authenticated(f"nexus_session={tok}"))

        # Original IP can sign in once lockout expires
        ok, status, _, tok2 = auth.login("482 917", "192.168.1.9", now=135.0)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertTrue(auth.is_authenticated(f"nexus_session={tok2}"))


class LanHttpTests(unittest.TestCase):
    def setUp(self):
        self.n = Nexus(_sim_cfg(), sim=True, lan=True)
        self.auth = LanAuth(pin="654321", max_failures=3, lockout_seconds=60.0)
        self.server = create_server(
            self.n, port=0, lan=True, lan_auth=self.auth, bind_host="127.0.0.1"
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.n.close()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        if headers:
            hdrs.update(headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_unauthenticated_access_blocked(self):
        # Login page returned without leaking dashboard CSRF token
        status, _, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("Session PIN", text)
        self.assertNotIn(self.server.nexus_token, text)

        # Public assets for login screen still load
        status, _, _ = self.req("GET", "/nexus-logo.png")
        self.assertEqual(status, 200)

        # Protected APIs require auth
        for path in ("/api/state", "/api/history", "/api/diagnostic-report"):
            status, _, _ = self.req("GET", path)
            self.assertEqual(status, 401, path)

        status, _, _ = self.req(
            "POST",
            "/api/action",
            body={"action": "toggle", "enabled": True},
            headers={"X-Nexus-Token": self.server.nexus_token},
        )
        self.assertEqual(status, 401)

        # External Host header rejected
        status, _, _ = self.req("GET", "/", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(status, 403)

    def test_login_actions_csrf_and_logout(self):
        # Wrong PIN fails with 401
        status, _, _ = self.req("POST", "/api/login", body={"pin": "000000"})
        self.assertEqual(status, 401)

        # Valid PIN succeeds and sets HttpOnly SameSite=Strict cookie
        status, headers, _ = self.req("POST", "/api/login", body={"pin": "654-321"})
        self.assertEqual(status, 200)
        set_cookie = headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        cookie_pair = set_cookie.split(";", 1)[0]

        # Authenticated GET / returns dashboard with CSRF token
        status, _, body = self.req("GET", "/", headers={"Cookie": cookie_pair})
        self.assertEqual(status, 200)
        match = re.search(r"token='([^']+)'", body.decode("utf-8"))
        self.assertIsNotNone(match)
        csrf = match.group(1)

        # State reports lan=True
        status, _, body = self.req("GET", "/api/state", headers={"Cookie": cookie_pair})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["lan"])

        # Action without CSRF token rejected (403)
        status, _, _ = self.req(
            "POST",
            "/api/action",
            body={"action": "toggle", "enabled": True},
            headers={"Cookie": cookie_pair},
        )
        self.assertEqual(status, 403)

        # Action with cookie + CSRF succeeds
        status, _, _ = self.req(
            "POST",
            "/api/action",
            body={"action": "toggle", "enabled": True},
            headers={"Cookie": cookie_pair, "X-Nexus-Token": csrf},
        )
        self.assertEqual(status, 200)
        self.assertTrue(self.n.enabled)

        # Logout revokes session
        status, headers, _ = self.req(
            "POST",
            "/api/logout",
            headers={"Cookie": cookie_pair, "X-Nexus-Token": csrf},
        )
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers.get("Set-Cookie", ""))

        status, _, _ = self.req("GET", "/api/state", headers={"Cookie": cookie_pair})
        self.assertEqual(status, 401)

    def test_localhost_mode_unchanged(self):
        local_n = Nexus(_sim_cfg(), sim=True, lan=False)
        local_srv = create_server(local_n, port=0, lan=False)
        local_port = local_srv.server_address[1]
        t = threading.Thread(target=local_srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", local_port, timeout=5)
            try:
                conn.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{local_port}"})
                resp = conn.getresponse()
                data = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertFalse(data["lan"])

                conn.request("POST", "/api/login", body=b"{}", headers={"Host": f"127.0.0.1:{local_port}"})
                self.assertEqual(conn.getresponse().status, 404)
            finally:
                conn.close()
        finally:
            local_srv.shutdown()
            local_srv.server_close()
            t.join(2)
            local_n.close()


if __name__ == "__main__":
    unittest.main()
