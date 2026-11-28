"""Dashboard checks. Run: .venv/bin/python -m unittest discover tests"""
import http.client
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from smart_organizer import brain, storage, web

TEST_PORT = 18420


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name)
        storage.DB_PATH = cls.dir / "history.db"
        storage.CONFIG_PATH = cls.dir / "config.json"
        cls.org = SimpleNamespace(folders=[cls.dir], paused=False, paused_until=0.0, dry_run=False,
                                  set_folders=lambda fs: setattr(cls.org, "folders", [Path(f) for f in fs]))
        cls.server = web.start(cls.org, TEST_PORT)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls._tmp.cleanup()

    def req(self, method, path, body="", host=f"127.0.0.1:{web.PORT}", origin=None):
        c = http.client.HTTPConnection("127.0.0.1", TEST_PORT, timeout=5)
        headers = {"Host": host, "Content-Type": "application/x-www-form-urlencoded"}
        if origin:
            headers["Origin"] = origin
        c.request(method, path, body, headers)
        r = c.getresponse()
        return r.status, r.read().decode()

    def test_page_and_activity(self):
        status, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Smart Organizer", body)
        self.assertEqual(self.req("GET", "/activity?q=x")[0], 200)

    def test_blocks_other_sites(self):
        self.assertEqual(self.req("POST", "/pause", "minutes=60", origin="https://evil.example")[0], 403)
        self.assertEqual(self.req("GET", "/", host="evil.example:8420")[0], 403)  # DNS rebinding
        self.assertEqual(self.org.paused_until, 0.0)

    def test_settings_saved_and_applied(self):
        f2 = self.dir / "Inbox"
        f2.mkdir(exist_ok=True)
        own = f"http://127.0.0.1:{web.PORT}"
        body = f"provider=openai&api_base=https://api.openai.com/v1&model=m1&api_key=sk-secret&folders={f2}"
        self.assertEqual(self.req("POST", "/settings", body, origin=own)[0], 303)
        cfg = storage.load_config()
        self.assertEqual((cfg["provider"], cfg["model"], cfg["keys"]), ("openai", "m1", {"openai": "sk-secret"}))
        self.assertEqual(storage.CONFIG_PATH.stat().st_mode & 0o777, 0o600)
        self.assertEqual(brain._settings, {"base": "https://api.openai.com/v1", "key": "sk-secret", "model": "m1"})
        self.assertEqual(self.org.folders, [f2])
        self.assertNotIn("sk-secret", self.req("GET", "/")[1])  # key never echoed back

        # switching provider without typing a key must not reuse OpenAI's key
        body = "provider=groq&api_base=https://api.groq.com/openai/v1&model=m2&api_key="
        self.req("POST", "/settings", body, origin=own)
        self.assertEqual(brain._settings["key"], "")
        self.assertEqual(storage.load_config()["keys"], {"openai": "sk-secret"})
        brain.configure({})

    def test_auto_provider_keeps_typed_address(self):
        _, conn = web.conn_from_form({"provider": "auto", "api_base": "http://192.168.1.20:11434/v1"})
        self.assertEqual(conn["base"], "http://192.168.1.20:11434/v1")
        _, conn = web.conn_from_form({"provider": "auto", "api_base": ""})
        self.assertEqual(conn["base"], "")

    def test_connection_needs_key_for_hosted(self):
        status, body = self.req("POST", "/test", "provider=openai&api_base=https://api.openai.com/v1&model=x",
                                origin=f"http://127.0.0.1:{web.PORT}")
        self.assertIn("API key", body)


if __name__ == "__main__":
    unittest.main()
