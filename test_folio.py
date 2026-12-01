"""Folio's checks: python3 -m unittest -v test_folio

They run the real server on a spare port in dry-run mode, so no window opens
and nothing is launched; the launch endpoint reports the command instead.
"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import subprocess
import tempfile

os.environ["FOLIO_DRY_RUN"] = "1"

# A throwaway list and checkout, so the tests read nobody's real projects.
_FIX = tempfile.mkdtemp(prefix="folio-test-")
CHECKOUT = os.path.join(_FIX, "web-app")
os.makedirs(CHECKOUT)
subprocess.run(["git", "init", "-q", CHECKOUT], check=True)
subprocess.run(["git", "-C", CHECKOUT, "remote", "add", "origin", "git@github.com:example/web-app.git"], check=True)
with open(os.path.join(_FIX, "projects.toml"), "w") as f:
    f.write(f"""
[[shelf]]
id = "main"
name = "Main"

[[project]]
id = "web"
name = "Web app"
shelf = "main"
site = "https://web.example.org"
path = "{CHECKOUT}"
links = [{{ label = "Admin", url = "https://admin.example.org" }}]

[[project]]
id = "notes"
name = "Notes"
shelf = "main"
""")
os.environ["FOLIO_MANIFEST"] = os.path.join(_FIX, "projects.toml")
import folio  # noqa: E402


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folio.DRY_RUN = True
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), folio.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def post(self, body, headers=None, ctype="application/json"):
        h = {"Content-Type": ctype, "Origin": self.base, "Sec-Fetch-Site": "same-origin"}
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        req = urllib.request.Request(self.base + "/api/open", data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_page_and_assets_serve(self):
        for path in ("/", "/app.js", "/app.css", "/fonts/Federo-Regular.woff2"):
            with urllib.request.urlopen(self.base + path) as r:
                self.assertEqual(r.status, 200, path)

    def test_static_cannot_escape(self):
        req = urllib.request.Request(self.base + "/../folio.py")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 404)

    def test_cross_origin_launch_is_refused(self):
        code, res = self.post({"id": "web", "action": "play"},
                              {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(code, 403)
        code, _ = self.post({"id": "web", "action": "play"}, {"Origin": None, "Sec-Fetch-Site": None})
        self.assertEqual(code, 403, "no Origin and no Sec-Fetch-Site must not launch")

    def test_non_json_is_refused(self):
        code, _ = self.post({"id": "web", "action": "play"}, ctype="text/plain")
        self.assertEqual(code, 415)

    def test_launch_commands_come_from_the_manifest(self):
        code, res = self.post({"id": "web", "action": "play"})
        self.assertEqual(code, 200)
        self.assertEqual(res["command"], ["omarchy-launch-webapp", "https://web.example.org"])
        code, res = self.post({"id": "web", "action": "link", "index": 0})
        self.assertEqual(res["command"][-1], "https://admin.example.org")
        code, res = self.post({"id": "web", "action": "link", "index": 99})
        self.assertEqual(code, 400)
        code, res = self.post({"id": "nope", "action": "play"})
        self.assertEqual(code, 404)
        code, res = self.post({"id": "notes", "action": "play"})
        self.assertEqual(code, 400, "a project with no site cannot Play")


class Routing(unittest.TestCase):
    """Where Terminal and Agent open. No window is touched: dry run, and the
    running-instance probe is replaced."""

    def setUp(self):
        folio.DRY_RUN = True
        self.saved = (folio.load_config, folio.td_windows, folio.default_terminal_id, folio.omarchy_default_agent)

    def tearDown(self):
        folio.load_config, folio.td_windows, folio.default_terminal_id, folio.omarchy_default_agent = self.saved

    def config(self, terminal="auto", agent="omarchy"):
        folio.load_config = lambda: {"terminal": terminal, "agent": agent}

    def test_running_td_gets_an_adopted_tab(self):
        self.config("terminal-delight", "claude")
        folio.td_windows = lambda: [4242, 99]
        code, res = folio.act("web", "agent", None)
        self.assertEqual(code, 200)
        cmd = res["command"]
        self.assertEqual(cmd[0:4], ["request-tab", "--pid", "4242", "--cwd"])
        self.assertEqual(cmd[-2:], ["--run", "claude"])
        self.assertIn("press Enter", res["where"])

    def test_no_running_td_seeds_a_window_not_a_restore(self):
        self.config("terminal-delight")
        folio.td_windows = lambda: []
        code, res = folio.act("web", "terminal", None)
        self.assertEqual(res["env"]["TD_SEED_CWD"], CHECKOUT)
        self.assertNotIn("TD_SEED_RESUME", res["env"])

    def test_auto_follows_omarchys_default_terminal(self):
        self.config("auto")
        folio.default_terminal_id = lambda: "foot.desktop"
        code, res = folio.act("web", "terminal", None)
        self.assertEqual(res["command"][2:4], ["xdg-terminal-exec", f"--dir={CHECKOUT}"])
        folio.default_terminal_id = lambda: "terminal-delight.desktop"
        folio.td_windows = lambda: [7]
        code, res = folio.act("web", "terminal", None)
        self.assertIn("request-tab", res["command"])

    def test_a_running_window_that_refuses_never_spawns_another(self):
        self.config("terminal-delight")
        folio.DRY_RUN = False
        folio.td_windows = lambda: [4242]
        saved = (folio.td_request_tab, folio._spawn)
        spawned = []
        folio.td_request_tab = lambda pid, cwd, run: "err ui gone"
        folio._spawn = lambda *a, **k: spawned.append(a) or {"ok": True}
        try:
            code, res = folio.act("web", "terminal", None)
        finally:
            folio.td_request_tab, folio._spawn = saved
            folio.DRY_RUN = True
        self.assertFalse(res["ok"])
        self.assertIn("did not take", res["error"])
        self.assertEqual(spawned, [], "a new window was started beside a running one")

    def test_an_older_window_is_named_plainly(self):
        self.config("terminal-delight")
        folio.DRY_RUN = False
        folio.td_windows = lambda: [4242]
        saved = folio.td_request_tab
        folio.td_request_tab = lambda pid, cwd, run: 'err unknown command "request-tab {}" — try: ping'
        try:
            code, res = folio.act("web", "terminal", None)
        finally:
            folio.td_request_tab = saved
            folio.DRY_RUN = True
        self.assertFalse(res["ok"])
        self.assertTrue("older than tab requests" in res["error"] or "td-wave-follow --now" in res["error"],
                        res["error"])

    def test_a_queued_request_is_a_success_that_waits_for_enter(self):
        self.config("terminal-delight", "claude")
        folio.DRY_RUN = False
        folio.td_windows = lambda: [4242]
        saved = (folio.td_request_tab, folio._focus_pid)
        sent, focused = [], []
        folio.td_request_tab = lambda pid, cwd, run: sent.append((pid, cwd, run)) or "queued"
        folio._focus_pid = focused.append
        try:
            code, res = folio.act("web", "agent", None)
        finally:
            folio.td_request_tab, folio._focus_pid = saved
            folio.DRY_RUN = True
        self.assertTrue(res["ok"] and res["queued"])
        self.assertEqual(sent, [(4242, CHECKOUT, "claude")])
        self.assertEqual(focused, [4242], "the window with the question is brought forward")

    def test_unknown_window_list_is_not_an_empty_one(self):
        self.config("terminal-delight")
        folio.td_windows = lambda: None
        code, res = folio.act("web", "terminal", None)
        self.assertFalse(res["ok"], "could-not-ask must not fall through to starting a window")

    def test_omarchy_default_agent_runs_through_omarchy(self):
        self.config("omarchy", "omarchy")
        folio.omarchy_default_agent = lambda: "opencode"
        code, res = folio.act("web", "agent", None)
        self.assertEqual(res["command"][-2:], ["omarchy-agent", "--inline"])
        self.assertEqual(res["agent"], "opencode")
        folio.omarchy_default_agent = lambda: None
        code, res = folio.act("web", "agent", None)
        self.assertEqual(code, 400, "no default agent is said, not guessed")


class Scan(unittest.TestCase):
    def test_scan_reads_what_a_checkout_says_and_nothing_else(self):
        root = tempfile.mkdtemp(prefix="folio-scan-")
        a = os.path.join(root, "site-one")
        os.makedirs(a)
        subprocess.run(["git", "init", "-q", a], check=True)
        with open(os.path.join(a, "README.md"), "w") as f:
            f.write("# site-one\n\n![badge](x.svg)\n\nA small site for **testing** the scan. More words.\n")
        with open(os.path.join(a, "CNAME"), "w") as f:
            f.write("one.example.org\n")
        b = os.path.join(root, "bare")
        os.makedirs(b)
        subprocess.run(["git", "init", "-q", b], check=True)
        os.makedirs(os.path.join(root, "not-a-repo"))
        text = folio.scan_toml([root])
        data = folio.tomllib.loads(text)
        by = {p["name"]: p for p in data["project"]}
        self.assertEqual(set(by), {"site-one", "bare"}, "only git checkouts")
        self.assertEqual(by["site-one"]["site"], "https://one.example.org")
        self.assertEqual(by["site-one"]["tagline"], "A small site for testing the scan.")
        self.assertNotIn("site", by["bare"], "no site is left out, not guessed")
        self.assertNotIn("tagline", by["bare"])

    def test_a_theme_list_falls_back_in_order(self):
        self.assertIsNone(folio.theme_dir(["no-such-theme-xyz"]))
        stock = next((p.name for b in folio.THEME_DIRS if b.is_dir() for p in b.iterdir()), None)
        if stock:
            self.assertEqual(folio.theme_dir(["no-such-theme-xyz", stock]).name, stock)


class Library(unittest.TestCase):
    def test_manifest_is_valid(self):
        m = folio.load_manifest()
        shelves = {s["id"] for s in m["shelves"]}
        for p in m["projects"]:
            self.assertIn(p["shelf"], shelves, p["id"])
            if p.get("site"):
                self.assertTrue(p["site"].startswith("https://"), p["id"])

    def test_unknown_is_not_zero(self):
        self.assertIsNone(folio.git_info(None), "no checkout listed is None, not an empty record")
        self.assertIsNone(folio.git_info("/nonexistent/folio-test"))
        lib = folio.library()
        for c in lib["projects"]:
            if not c["path"]:
                self.assertIsNone(c["path_exists"])

    def test_access_redirect_reads_as_gated(self):
        class FakeErr(urllib.error.HTTPError):
            pass
        orig = folio._opener.open
        def fake(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                         {"Location": "https://x.cloudflareaccess.com/cdn-cgi/access/login"}, None)
        folio._opener.open = fake
        try:
            self.assertEqual(folio.check_site("https://example.invalid")["state"], "gated")
        finally:
            folio._opener.open = orig


if __name__ == "__main__":
    unittest.main()
