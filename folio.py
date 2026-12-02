#!/usr/bin/env python3
"""Folio: an app store for our own projects, served on loopback.

Standard library only. Reads projects.toml, enriches each card from the
machine (git checkout, logo, Omarchy theme wallpaper, live site status) and
serves a page that opens sites as Omarchy web apps, repos in the browser and
checkouts in Terminal Delight.

    python3 folio.py serve [--port 7316]
    python3 folio.py check            # print the enriched library as JSON
    python3 folio.py shots            # screenshot public sites for card art (headless)
    python3 folio.py scan [--write]   # a starter list from your project folders

Absent is never zero here: a project with no checkout reports `git: null`,
a site nobody has checked yet reports `status: null`, and the page draws
those as unknown rather than as "nothing".
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import errno
import hashlib
import json
import mimetypes
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "folio"
EXAMPLE_MANIFEST = ROOT / "examples" / "projects.toml"


def manifest_path() -> tuple[Path, str]:
    """Which list Folio reads, and whose it is: `FOLIO_MANIFEST` when set,
    else the person's own `~/.config/folio/projects.toml`, else the bundled
    example shelf. Read on every request, so writing a list needs no restart."""
    env = os.environ.get("FOLIO_MANIFEST")
    if env:
        return Path(env).expanduser(), "yours"
    own = CONFIG_DIR / "projects.toml"
    if own.is_file():
        return own, "yours"
    return EXAMPLE_MANIFEST, "example"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "folio"
OMARCHY_CURRENT = Path.home() / ".local/state/omarchy/current"
THEME_DIRS = [Path.home() / ".config/omarchy/themes", Path("/usr/share/omarchy/themes")]
DRY_RUN = os.environ.get("FOLIO_DRY_RUN") == "1"
STATUS_TTL = 300  # seconds a site check stays fresh
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".gif"}

LOGO_CANDIDATES = [
    "folio-logo.svg", "folio-logo.png",
    "public/logo.svg", "public/logo.png", "public/icon.svg", "public/icon.png",
    "app/icon.svg", "app/icon.png", "src/app/icon.svg", "src/app/icon.png",
    "public/favicon.svg", "public/apple-touch-icon.png", "favicon.svg", "icon.svg",
    "logo.svg", "logo.png", "assets/logo.svg", "assets/logo.png", "assets/icon.png",
    "static/favicon.svg", "site/favicon.svg", "docs/favicon.svg", "web/favicon.svg",
    "app/favicon.ico", "src/app/favicon.ico", "public/favicon.ico", "favicon.ico",
]


# ── manifest ────────────────────────────────────────────────────────────────

def load_manifest() -> dict:
    path, _ = manifest_path()
    with path.open("rb") as f:
        data = tomllib.load(f)
    projects = data.get("project", [])
    seen = set()
    for p in projects:
        for key in ("id", "name", "shelf"):
            if not p.get(key):
                raise ValueError(f"project {p!r} is missing {key}")
        if p["id"] in seen:
            raise ValueError(f"duplicate project id {p['id']}")
        seen.add(p["id"])
        if p.get("path"):
            p["path"] = str(Path(p["path"]).expanduser())
    return {"shelves": data.get("shelf", []), "projects": projects}


def project_by_id(pid: str) -> dict | None:
    return next((p for p in load_manifest()["projects"] if p["id"] == pid), None)


# ── themes ──────────────────────────────────────────────────────────────────

def theme_dir(name) -> Path | None:
    """The first installed theme of `name`, which may be one name or a list
    in order of preference (`["praus", "vantablack"]`: our own theme where it
    is installed, a stock one everywhere else)."""
    if not name:
        return None
    for n in ([name] if isinstance(name, str) else list(name)):
        if not isinstance(n, str):
            continue
        for base in THEME_DIRS:
            d = base / n
            if d.is_dir():
                return d
    return None


def theme_colors(d: Path | None) -> dict | None:
    if not d or not (d / "colors.toml").is_file():
        return None
    try:
        with (d / "colors.toml").open("rb") as f:
            raw = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError):
        return None
    keep = ("mode", "accent", "background", "foreground", "muted", "selection",
            "red", "orange", "yellow", "green", "cyan", "blue", "magenta",
            "dark_background", "lighter_background", "dark_foreground", "bright_yellow")
    return {k: raw[k] for k in keep if isinstance(raw.get(k), str)}


def theme_wallpaper(d: Path | None) -> Path | None:
    if not d:
        return None
    bg = d / "backgrounds"
    if not bg.is_dir():
        return None
    files = sorted(p for p in bg.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT)
    return files[0] if files else None


def preview_theme() -> Path | None:
    """`FOLIO_THEME=<name>` renders Folio in another installed theme without
    changing the desktop's: for screenshots and trying a look."""
    name = os.environ.get("FOLIO_THEME")
    return theme_dir(name) if name else None


def current_theme() -> dict:
    pv = preview_theme()
    if pv:
        return {"name": pv.name, "colors": theme_colors(pv)}
    name = None
    try:
        name = (OMARCHY_CURRENT / "theme.name").read_text().strip()
    except OSError:
        pass
    return {"name": name, "colors": theme_colors(OMARCHY_CURRENT / "theme")}


# ── images ──────────────────────────────────────────────────────────────────

def thumbnail(src: Path, width: int) -> Path:
    """A downscaled copy, cached by source path and mtime. Wallpapers run to
    6880 px; twenty of those would stall the page."""
    if src.suffix.lower() in {".svg", ".ico"} or not shutil.which("magick"):
        return src
    st = src.stat()
    key = hashlib.sha1(f"{src}:{st.st_mtime_ns}:{width}".encode()).hexdigest()[:16]
    out = CACHE / "thumbs" / f"{key}.webp"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.webp")
        r = subprocess.run(["magick", f"{src}[0]", "-resize", f"{width}x>", "-quality", "82", str(tmp)],
                           capture_output=True, timeout=60)
        if r.returncode != 0 or not tmp.exists():
            return src
        tmp.replace(out)
    return out


def find_logo(p: dict) -> Path | None:
    if p.get("logo"):
        lp = Path(p["logo"]).expanduser()
        if not lp.is_absolute() and p.get("path"):
            lp = Path(p["path"]) / lp
        return lp if lp.is_file() else None
    if not p.get("path"):
        return None
    base = Path(p["path"])
    for rel in LOGO_CANDIDATES:
        c = base / rel
        if c.is_file() and c.stat().st_size < 2_000_000:
            return c
    return None


def find_art(p: dict) -> tuple[Path | None, str | None]:
    """Card art and where it came from: the manifest, a screenshot, or the
    card's Omarchy theme wallpaper."""
    if p.get("art"):
        ap = Path(p["art"]).expanduser()
        if not ap.is_absolute():
            ap = manifest_path()[0].parent / ap
        if ap.is_file():
            return ap, "manifest"
    wp = theme_wallpaper(theme_dir(p.get("theme")))
    if wp:
        return wp, "wallpaper"
    shot = shot_path(p)
    if shot:
        return shot, "screenshot"
    return None, None


def shot_path(p: dict) -> Path | None:
    shot = CACHE / "shots" / f"{p['id']}.png"
    return shot if shot.is_file() else None


# ── git ─────────────────────────────────────────────────────────────────────

REMOTE_RE = re.compile(r"(?:github(?:-[a-z]+)?|github\.com)[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")


def git_info(path: str | None) -> dict | None:
    """None when there is no checkout to read. Each field inside is None when
    git could not answer it, which is not the same as zero."""
    if not path or not Path(path).is_dir():
        return None

    def run(*args: str) -> str | None:
        try:
            r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=8)
        except (subprocess.TimeoutExpired, OSError):
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    if run("rev-parse", "--is-inside-work-tree") != "true":
        return {"checkout": True, "git": False}
    log = run("log", "-1", "--format=%cI%x00%s")
    when, subject = (log.split("\x00", 1) + [None])[:2] if log else (None, None)
    porcelain = run("status", "--porcelain", "--untracked-files=no")
    remote = run("remote", "get-url", "origin")
    repo = None
    if remote:
        m = REMOTE_RE.search(remote)
        if m:
            repo = f"{m.group(1)}/{m.group(2)}"
    return {
        "checkout": True,
        "git": True,
        "branch": run("branch", "--show-current"),
        "last_commit_at": when,
        "last_commit": subject,
        "changed_files": None if porcelain is None else len([l for l in porcelain.splitlines() if l.strip()]),
        "repo": repo,
    }


# ── live status ─────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)
_status_cache: dict[str, dict] = {}
_status_lock = threading.Lock()


def check_site(url: str) -> dict:
    """up | gated | redirect | down | unreachable | local | missing, with the HTTP code when there was one.

    A site that is a page on this machine (a file:// address) is not fetched: it is "local" when the file is there and
    "missing" when it is not. There is no server to be up or down, so neither word is used for it."""
    if url.startswith("file://"):
        there = Path(unquote(urlparse(url).path)).is_file()
        return {"state": "local" if there else "missing", "code": None, "detail": None if there else "no such file",
                "ms": 0, "checked_at": time.time()}
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "folio/0.1 (local launcher)"})
    started = time.monotonic()
    code, location, state = None, None, None
    try:
        with _opener.open(req, timeout=8) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
        location = e.headers.get("Location")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"state": "unreachable", "code": None, "detail": str(getattr(e, "reason", e))[:120],
                "ms": round((time.monotonic() - started) * 1000), "checked_at": time.time()}
    if code is not None and 200 <= code < 300:
        state = "up"
    elif code in (301, 302, 303, 307, 308):
        host = urlparse(location or "").hostname or ""
        state = "gated" if host.endswith("cloudflareaccess.com") else "redirect"
    else:
        state = "down"
    return {"state": state, "code": code, "detail": None,
            "ms": round((time.monotonic() - started) * 1000), "checked_at": time.time()}


def statuses(force: bool = False) -> dict:
    projects = load_manifest()["projects"]
    now = time.time()
    todo = []
    with _status_lock:
        for p in projects:
            url = p.get("site")
            if not url:
                continue
            cached = _status_cache.get(url)
            if force or not cached or now - cached["checked_at"] > STATUS_TTL:
                todo.append(url)
    if todo:
        with cf.ThreadPoolExecutor(max_workers=12) as ex:
            for url, res in zip(todo, ex.map(check_site, todo)):
                with _status_lock:
                    _status_cache[url] = res
    with _status_lock:
        return {p["id"]: _status_cache.get(p["site"]) for p in projects if p.get("site")}


# ── library ─────────────────────────────────────────────────────────────────

def library() -> dict:
    m = load_manifest()
    projects = m["projects"]
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        gits = list(ex.map(lambda p: git_info(p.get("path")), projects))
    out = []
    for p, g in zip(projects, gits):
        td = theme_dir(p.get("theme"))
        art, art_source = find_art(p)
        logo = find_logo(p)
        repo = p.get("repo") or (g or {}).get("repo")
        card = {
            "id": p["id"],
            "name": p["name"],
            "tagline": p.get("tagline"),
            "shelf": p["shelf"],
            "site": p.get("site"),
            "access": p.get("access"),
            "path": p.get("path"),
            "path_exists": bool(p.get("path") and Path(p["path"]).is_dir()) if p.get("path") else None,
            "repo": repo,
            "repo_url": f"https://github.com/{repo}" if repo else None,
            "tags": p.get("tags", []),
            "featured": bool(p.get("featured")),
            "links": [l for l in p.get("links", []) if l.get("url", "").startswith(("https://", "http://"))],
            "theme": td.name if td else (p.get("theme") if isinstance(p.get("theme"), str) else None),
            "theme_found": td is not None if p.get("theme") else None,
            "colors": theme_colors(td),
            "art": f"/art/{p['id']}" if art else None,
            "art_source": art_source,
            "logo": f"/logo/{p['id']}" if logo else None,
            "shot": f"/shot/{p['id']}" if shot_path(p) else None,
            "git": g,
        }
        out.append(card)
    agent_run, agent_name = agent_command()
    launch = {"terminal": terminal_mode(), "agent": agent_name, "agent_command": agent_run}
    return {"shelves": m["shelves"], "projects": out, "theme": current_theme(), "dry_run": DRY_RUN,
            "launch": launch, "manifest": {"path": str(manifest_path()[0]), "whose": manifest_path()[1]}}


# ── actions ─────────────────────────────────────────────────────────────────

def _spawn(cmd: list[str], env: dict | None = None, where: str | None = None) -> dict:
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "command": cmd, "env": env, "where": where}
    if not shutil.which(cmd[0]):
        return {"ok": False, "error": f"{cmd[0]} is not installed"}
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, cwd=str(Path.home()),
                     env={**os.environ, **env} if env else None)
    return {"ok": True, "command": cmd, "where": where}


# ── terminals and agents ────────────────────────────────────────────────────
#
# Where a checkout opens is the person's choice, not Folio's. The default
# ("auto") follows Omarchy's default terminal; when that terminal is Terminal
# Delight and one is running, the checkout opens as a new tab (filed under
# UNFILED) in that window rather than as another window. A per-person file
# can pin either choice, and names the agent the Agent button starts:
#
#   ~/.config/folio/config.toml
#   [launch]
#   terminal = "auto"        # auto | terminal-delight | omarchy
#   agent = "omarchy"        # omarchy = Omarchy's default agent; or a command, e.g. "claude"

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "folio" / "config.toml"


def load_config() -> dict:
    try:
        with CONFIG.open("rb") as f:
            raw = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        raw = {}
    launch = raw.get("launch", {}) if isinstance(raw.get("launch"), dict) else {}
    terminal = launch.get("terminal", "auto")
    if terminal not in ("auto", "terminal-delight", "omarchy"):
        terminal = "auto"
    agent = launch.get("agent", "omarchy")
    return {"terminal": terminal, "agent": agent if isinstance(agent, str) and agent.strip() else "omarchy"}


def default_terminal_id() -> str | None:
    """The desktop id xdg-terminal-exec starts first, which is what `omarchy
    default terminal` sets. None when no list names one."""
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    for name in ("hyprland-xdg-terminals.list", "xdg-terminals.list"):
        f = base / name
        if not f.is_file():
            continue
        for line in f.read_text(errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    return None


def terminal_mode() -> str:
    mode = load_config()["terminal"]
    if mode == "auto":
        return "terminal-delight" if (default_terminal_id() or "").startswith("terminal-delight") else "omarchy"
    return mode


def omarchy_default_agent() -> str | None:
    if not shutil.which("omarchy-default-agent"):
        return None
    try:
        r = subprocess.run(["omarchy-default-agent"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None


def agent_command() -> tuple[str | None, str | None]:
    """(command line, its name). Omarchy's default agent runs through
    `omarchy-agent --inline`, so it starts with the same flags Omarchy gives it."""
    agent = load_config()["agent"]
    if agent == "omarchy":
        name = omarchy_default_agent()
        return ("omarchy-agent --inline", name) if name else (None, None)
    return agent, shlex.split(agent)[0]


def _log(msg: str) -> None:
    print(f"folio: {msg}", file=sys.stderr, flush=True)  # the service's journal


def td_ctl_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/terminal-delight-{os.getuid()}")) / "terminal-delight"


def td_windows() -> list[int] | None:
    """Running Terminal Delight windows that have a control socket, best first:
    the one on the active workspace, then by how recently each was focused.
    Hyprland's window list decides what is running, not a ping, because a ping
    that waits on a busy window looks exactly like no window at all. None when
    Hyprland could not be asked, which is not the same as no windows."""
    try:
        clients = json.loads(subprocess.run(["hyprctl", "clients", "-j"], capture_output=True,
                                            text=True, timeout=5).stdout or "null")
        active = json.loads(subprocess.run(["hyprctl", "activeworkspace", "-j"], capture_output=True,
                                           text=True, timeout=5).stdout or "null")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    if not isinstance(clients, list):
        return None
    active_id = active.get("id") if isinstance(active, dict) else None
    tds = [c for c in clients if c.get("class") == "terminal-delight" and isinstance(c.get("pid"), int)]
    tds.sort(key=lambda c: (c.get("workspace", {}).get("id") != active_id, c.get("focusHistoryID", 10**6)))
    return [c["pid"] for c in tds if (td_ctl_dir() / f"ctl-{c['pid']}.sock").exists()]


def td_target() -> int | None:
    wins = td_windows()
    return wins[0] if wins else None


def td_request_tab(pid: int, cwd: str, run: str | None) -> str:
    """Ask the window for a tab (`request-tab`) and return its reply. A live
    window refuses `adopt` from every caller; this it takes, and answers
    `queued`: the window shows the question and only the person's Enter or
    click there opens the tab. Sent straight to the control socket rather than
    through the ctl CLI, whose 800 ms wait is short for a busy window."""
    import socket
    payload = {"cwd": cwd, "from": "Folio"}
    if run:
        payload["run"] = run
    line = "request-tab " + json.dumps(payload) + "\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(td_ctl_dir() / f"ctl-{pid}.sock"))
        s.sendall(line.encode())
        reply = b""
        while not reply.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            reply += chunk
    return reply.decode(errors="replace").strip()


def _focus_pid(pid: int) -> None:
    for cmd in (["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "pid:{pid}" }})'],
                ["hyprctl", "dispatch", "focuswindow", f"pid:{pid}"]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return
        if r.returncode == 0 and "error" not in r.stdout.lower():
            return


def older_window_words() -> str:
    """What to say when the running window predates tab requests. When the
    follower has a newer build installed and is only waiting for the person to
    step away, say that and how to swap now; otherwise just that it is old."""
    state = Path.home() / ".local/state/terminal-delight/wave-follow.json"
    try:
        status = json.loads(state.read_text()).get("status")
    except (OSError, json.JSONDecodeError, AttributeError):
        status = None
    if status == "waiting-away":
        return ("Your Terminal Delight window is still on the old build. The new one is installed and "
                "swaps in when you step away, or now with: td-wave-follow --now")
    return "This Terminal Delight is older than tab requests; it takes them once it is updated."


def open_terminal(path: str, run: str | None = None) -> dict:
    mode = terminal_mode()
    if mode == "terminal-delight":
        td = shutil.which("terminal-delight") or "terminal-delight"
        wins = td_windows()
        _log(f"open {path} run={run!r}: terminal-delight, windows={wins}")
        if wins:
            pid = wins[0]
            where = "Terminal Delight — press Enter there to open the tab"
            cmd = ["request-tab", "--pid", str(pid), "--cwd", path] + (["--run", run] if run else [])
            if DRY_RUN:
                return {"ok": True, "dry_run": True, "command": cmd, "where": where}
            try:
                reply = td_request_tab(pid, path, run)
            except OSError as e:
                reply = f"err {type(e).__name__}: {e}"
            _log(f"request-tab -> window {pid}: {reply!r}")
            if reply == "queued":
                _focus_pid(pid)
                return {"ok": True, "command": cmd, "where": where, "queued": True}
            # A window is running and did not take the question. Opening another
            # window is the one thing not wanted here, so say so instead.
            if reply.startswith("err unknown command"):
                return {"ok": False, "error": older_window_words()}
            if reply.startswith("err busy"):
                return {"ok": False, "error": "Terminal Delight is already asking about a tab; answer that one first."}
            return {"ok": False, "error": f"Terminal Delight (window {pid}) did not take the request: {reply}"}
        if wins is None:
            return {"ok": False, "error": "could not ask Hyprland which Terminal Delight windows are open"}
        # None running: start one seeded with this checkout, the way td-send
        # does, rather than a bare launch that restores a saved layout.
        env = {"TD_SEED_CWD": path}
        if run:
            env["TD_SEED_RESUME"] = run
        return _spawn(["uwsm-app", "--", td], env=env, where="a new Terminal Delight window (none was running)")
    _log(f"open {path} run={run!r}: {mode}")
    cmd = ["uwsm-app", "--", "xdg-terminal-exec", f"--dir={path}"] + (shlex.split(run) if run else [])
    return _spawn(cmd, where="Omarchy's default terminal")


def _install_icon(p: dict) -> str:
    """omarchy-webapp-install wants an icon URL or a file. Prefer the logo,
    rasterised, because the launcher cannot draw an .ico or an .svg everywhere."""
    logo = find_logo(p)
    out = CACHE / "icons" / f"{p['id']}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    if logo and shutil.which("magick"):
        r = subprocess.run(["magick", "-background", "none", f"{logo}[0]", "-resize", "256x256",
                            "-gravity", "center", "-extent", "256x256", str(out)], capture_output=True, timeout=30)
        if r.returncode == 0:
            return str(out)
    # No logo: a monogram tile in the card's theme colours, in Federo.
    colors = theme_colors(theme_dir(p.get("theme"))) or {}
    words = re.sub(r"[^\w ]", " ", p["name"]).split()
    mono = (words[0][0] + words[1][0] if len(words) > 1 else (words[0][:2] if words else "?")).upper()
    font = STATIC / "fonts" / "Federo-Regular.ttf"
    if shutil.which("magick"):
        cmd = ["magick", "-size", "256x256", "xc:none",
               "-fill", colors.get("background", "#101010"), "-draw", "roundrectangle 8,8 248,248 52,52",
               "-stroke", colors.get("accent", "#86917B"), "-strokewidth", "6", "-fill", "none",
               "-draw", "roundrectangle 11,11 245,245 50,50", "-stroke", "none",
               "-fill", colors.get("accent", "#86917B"), "-gravity", "center", "-pointsize", "112"]
        if font.is_file():
            cmd += ["-font", str(font)]
        cmd += ["-annotate", "+0+4", mono, str(out)]
        if subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0:
            return str(out)
    return str(STATIC / "folio-icon.png")


def act(pid: str, action: str, index: int | None) -> tuple[int, dict]:
    p = project_by_id(pid)
    if not p:
        return 404, {"ok": False, "error": "no such project"}
    links = [l for l in p.get("links", []) if l.get("url", "").startswith(("https://", "http://"))]
    path = p.get("path")
    if action == "play":
        if not p.get("site"):
            return 400, {"ok": False, "error": "this project has no site"}
        return 200, _spawn(["omarchy-launch-webapp", p["site"]])
    if action == "link":
        if index is None or not (0 <= index < len(links)):
            return 400, {"ok": False, "error": "no such link"}
        return 200, _spawn(["omarchy-launch-webapp", links[index]["url"]])
    if action == "repo":
        g = git_info(path)
        repo = p.get("repo") or (g or {}).get("repo")
        if not repo:
            return 400, {"ok": False, "error": "no GitHub repository known"}
        return 200, _spawn(["omarchy-launch-browser", f"https://github.com/{repo}"])
    if action in ("terminal", "agent", "files"):
        if not path or not Path(path).is_dir():
            return 400, {"ok": False, "error": "no checkout on this machine"}
        if action == "files":
            return 200, _spawn(["uwsm-app", "--", "nautilus", "--new-window", path], where="Files")
        if action == "terminal":
            return 200, open_terminal(path)
        run, name = agent_command()
        if not run:
            return 400, {"ok": False, "error": "no default agent: choose one with `omarchy default agent <name>`"}
        res = open_terminal(path, run)
        res["agent"] = name
        return 200, res
    if action == "install":
        if not p.get("site"):
            return 400, {"ok": False, "error": "this project has no site to install"}
        name = re.sub(r"[/\\]", "-", p["name"])
        icon = _install_icon(p) if not DRY_RUN else "<icon>"
        if DRY_RUN:
            return 200, _spawn(["omarchy-webapp-install", name, p["site"], icon])
        r = subprocess.run(["omarchy-webapp-install", name, p["site"], icon],
                           capture_output=True, text=True, timeout=60)
        ok = r.returncode == 0
        return (200 if ok else 500), {"ok": ok, "detail": (r.stdout + r.stderr).strip()[-400:]}
    return 400, {"ok": False, "error": f"unknown action {action}"}


# ── http ────────────────────────────────────────────────────────────────────

def peer_uid(client: tuple, server_port: int) -> int | None:
    """The uid that owns the other end of a loopback TCP connection, read from
    /proc/net/tcp: the row whose local end is the client's address and whose far
    end is our port. None when it cannot be found, which the caller refuses."""
    try:
        want = f"{socket.inet_aton(client[0])[::-1].hex().upper()}:{client[1]:04X}"
        with open("/proc/net/tcp") as f:
            next(f)
            for line in f:
                cols = line.split()
                if cols[1] == want and cols[2].endswith(f":{server_port:04X}"):
                    return int(cols[7])
    except (OSError, StopIteration, ValueError, IndexError):
        return None
    return None


# Every response but the page itself is served under a sandbox, so a hostile
# SVG logo or HTML art opened directly runs no script on Folio's origin.
SANDBOX_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; font-src 'self'; sandbox"
PAGE_CSP = "frame-ancestors 'none'"


class Handler(BaseHTTPRequestHandler):
    server_version = "folio/0.1"

    def log_message(self, fmt, *args):  # quiet unless asked
        if os.environ.get("FOLIO_LOG"):
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store", page: bool = False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Security-Policy", PAGE_CSP if page else SANDBOX_CSP)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _file(self, path: Path, cache: str = "max-age=300", page: bool = False):
        if not path or not path.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".webp":
            ctype = "image/webp"
        self._send(200, path.read_bytes(), ctype, cache, page)

    def _refusal(self) -> str | None:
        """Why this request may not be served, or None. Two checks, before any
        route: the Host must be Folio's own loopback address (a DNS-rebound name
        is not), and the connection must come from this user, since loopback is
        open to every account on the machine and headers can be forged."""
        port = self.server.server_address[1]
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].lower() not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return "unexpected Host"
        if peer_uid(self.client_address, port) != os.getuid():
            return "not this user's connection"
        return None

    def _same_origin(self) -> bool:
        """Any web page in the browser can POST to loopback. Only Folio's own
        page may trigger a launch."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site")
        if site and site not in ("same-origin", "none"):
            return False
        if origin is None:
            return site == "same-origin"
        return urlparse(origin).netloc == host and urlparse(origin).hostname in ("127.0.0.1", "localhost")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        if why := self._refusal():
            return self._send(403, why.encode(), "text/plain")
        try:
            if path in ("/", "/index.html"):
                return self._file(STATIC / "index.html", "no-store", page=True)
            if path == "/api/library":
                return self._json(200, library())
            if path == "/api/status":
                force = "force=1" in (urlparse(self.path).query or "")
                return self._json(200, statuses(force))
            if path == "/api/theme":
                return self._json(200, current_theme())
            if path == "/bg":
                pv = preview_theme()
                bg = theme_wallpaper(pv) if pv else OMARCHY_CURRENT / "background"
                return self._file(thumbnail(bg.resolve(), 2560) if bg and bg.exists() else None, "no-store")
            if path.startswith("/art/"):
                p = project_by_id(path[5:])
                art = find_art(p)[0] if p else None
                return self._file(thumbnail(art, 960) if art else None)
            if path.startswith("/shot/"):
                p = project_by_id(path[6:])
                sp = shot_path(p) if p else None
                return self._file(thumbnail(sp, 1280) if sp else None)
            if path.startswith("/logo/"):
                p = project_by_id(path[6:])
                return self._file(find_logo(p) if p else None)
            rel = path.lstrip("/")
            target = (STATIC / rel).resolve()
            if STATIC.resolve() in target.parents and target.is_file():
                return self._file(target, "max-age=60")
            return self._send(404, b"not found", "text/plain")
        except Exception as e:  # a broken card must not take the page down
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        path = urlparse(self.path).path
        if why := self._refusal():
            return self._json(403, {"ok": False, "error": why})
        if path != "/api/open":
            return self._json(404, {"ok": False, "error": "not found"})
        if not self._same_origin():
            return self._json(403, {"ok": False, "error": "cross-origin request refused"})
        if not (self.headers.get("Content-Type", "").startswith("application/json")):
            return self._json(415, {"ok": False, "error": "JSON only"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
            idx = body.get("index")
            code, res = act(str(body.get("id", "")), str(body.get("action", "")),
                            idx if isinstance(idx, int) else None)
        except (ValueError, json.JSONDecodeError) as e:
            code, res = 400, {"ok": False, "error": str(e)}
        except Exception as e:
            code, res = 500, {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return self._json(code, res)


# ── screenshots ─────────────────────────────────────────────────────────────

def shots(only: list[str]) -> int:
    """Headless Chromium captures of public sites, for card art. Gated sites
    answer with a login page, so they keep their wallpaper."""
    browser = shutil.which("chromium") or shutil.which("google-chrome-stable")
    if not browser:
        print("no chromium", file=sys.stderr)
        return 2
    st = statuses(force=True)
    out_dir = CACHE / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in load_manifest()["projects"]:
        if only and p["id"] not in only:
            continue
        s = st.get(p["id"])
        if not p.get("site") or not s or s["state"] not in ("up", "redirect"):
            print(f"skip  {p['id']:28} {s['state'] if s else 'no site'}")
            continue
        out = out_dir / f"{p['id']}.png"
        env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
        cmd = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               f"--user-data-dir={CACHE / 'chromium-profile'}", "--window-size=1280,720",
               "--virtual-time-budget=6000", f"--screenshot={out}", p["site"]]
        r = subprocess.run(cmd, capture_output=True, timeout=60, env=env)
        print(f"{'shot ' if r.returncode == 0 and out.exists() else 'FAIL '} {p['id']:28} {p['site']}")
    return 0


# ── scan ────────────────────────────────────────────────────────────────────
#
# A starter list for someone who has none, with no agent: every git checkout
# one level under the usual project folders. It reads only what each checkout
# says about itself, and leaves out what it cannot read rather than guessing.

SCAN_ROOTS = ["~/Work", "~/work", "~/src", "~/code", "~/projects", "~/Projects", "~/dev"]
ACTIVE_DAYS = 30


def _readme_line(d: Path) -> str | None:
    """The README's first sentence of prose, without markdown: headings,
    badges, images, HTML and fences are skipped. None when there is none."""
    for name in ("README.md", "README", "README.markdown", "readme.md"):
        f = d / name
        if not f.is_file():
            continue
        fence = False
        for line in f.read_text(errors="replace").splitlines()[:80]:
            t = line.strip()
            if t.startswith("```"):
                fence = not fence
                continue
            if fence or not t or t.startswith(("#", "<", "[!", "![", "|", "---", "===", ">")):
                continue
            if re.match(r"^\[!\[|^\[\]", t):
                continue
            t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
            t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
            t = re.sub(r"[*_`]+", "", t).strip()
            if len(t) < 12:
                continue
            sentence = re.split(r"(?<=[.!?])\s", t, maxsplit=1)[0]
            return sentence[:140].rstrip() if len(sentence) <= 140 else sentence[:137].rstrip() + "…"
        return None
    return None


def _site_of(d: Path) -> str | None:
    """A site the checkout itself declares: CNAME, package.json homepage,
    Cargo.toml or pyproject.toml homepage. https only. None when none says."""
    cands: list[str] = []
    cname = d / "CNAME"
    if cname.is_file():
        host = cname.read_text(errors="replace").strip().splitlines()[0:1]
        if host and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host[0].strip(), re.I):
            cands.append("https://" + host[0].strip())
    try:
        cands.append(json.loads((d / "package.json").read_text()).get("homepage") or "")
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    for name, get in (("Cargo.toml", lambda t: t.get("package", {}).get("homepage")),
                      ("pyproject.toml", lambda t: (t.get("project", {}).get("urls") or {}).get("Homepage"))):
        try:
            with (d / name).open("rb") as f:
                cands.append(get(tomllib.load(f)) or "")
        except (OSError, tomllib.TOMLDecodeError, AttributeError):
            pass
    for c in cands:
        if isinstance(c, str) and c.startswith("https://") and "github.com" not in c:
            return c
    return None


def _installed_themes() -> list[str]:
    names = set()
    for base in THEME_DIRS:
        if base.is_dir():
            names.update(p.name for p in base.iterdir() if theme_wallpaper(p))
    return sorted(names)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


def scan_projects(roots: list[str]) -> list[dict]:
    """Every git checkout one level under `roots`, newest commit first. A
    linked worktree (`.git` is a file) is left out: it is a copy of a
    checkout already listed."""
    seen_dirs: set[Path] = set()
    found: list[dict] = []
    for root in roots:
        r = Path(root).expanduser()
        if not r.is_dir():
            continue
        for d in sorted(p for p in r.iterdir() if p.is_dir() and not p.name.startswith(".")):
            real = d.resolve()
            if real in seen_dirs or not (d / ".git").is_dir():
                continue
            seen_dirs.add(real)
            g = git_info(str(d)) or {}
            found.append({
                "dir": d,
                "name": d.name,
                "tagline": _readme_line(d),
                "site": _site_of(d),
                "repo": g.get("repo"),
                "when": g.get("last_commit_at"),
            })
    found.sort(key=lambda p: p["when"] or "", reverse=True)
    return found


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def scan_toml(roots: list[str]) -> str:
    found = scan_projects(roots)
    themes = _installed_themes()
    now = time.time()

    def active(p: dict) -> bool:
        if not p["when"]:
            return False
        try:
            from datetime import datetime
            return now - datetime.fromisoformat(p["when"]).timestamp() < ACTIVE_DAYS * 86400
        except ValueError:
            return False

    featured = {id(p) for p in [p for p in found if p["site"]][:4]} or {id(p) for p in found[:3]}
    used: set[str] = set()
    out = [
        "# Made by `folio scan` from " + ", ".join(roots) + ".",
        "# Edit freely: rename, move cards between shelves, add sites and logos.",
        "# Field meanings: examples/projects.toml in the Folio repository.",
        "",
        "[[shelf]]", 'id = "active"', 'name = "Active"', f'blurb = "A commit in the last {ACTIVE_DAYS} days."', "",
        "[[shelf]]", 'id = "quiet"', 'name = "Quiet"', 'blurb = "Everything else."', "",
    ]
    for p in found:
        pid = _slug(p["name"])
        n = 2
        while pid in used:
            pid = f"{_slug(p['name'])}-{n}"
            n += 1
        used.add(pid)
        out += ["[[project]]", f"id = {_toml_str(pid)}", f"name = {_toml_str(p['name'])}"]
        if p["tagline"]:
            out.append(f"tagline = {_toml_str(p['tagline'])}")
        out.append(f'shelf = "{"active" if active(p) else "quiet"}"')
        if p["site"]:
            out.append(f"site = {_toml_str(p['site'])}")
        home = str(Path.home())
        path = str(p["dir"])
        out.append(f"path = {_toml_str('~' + path[len(home):] if path.startswith(home + '/') else path)}")
        if themes:
            out.append(f"theme = {_toml_str(themes[int(hashlib.sha1(pid.encode()).hexdigest(), 16) % len(themes)])}")
        if id(p) in featured:
            out.append("featured = true")
        out.append("")
    return "\n".join(out)


def scan_cmd(roots: list[str], write: bool, force: bool) -> int:
    roots = roots or SCAN_ROOTS
    text = scan_toml(roots)
    tomllib.loads(text)  # what it writes must read back
    count = text.count("[[project]]")
    if not write:
        print(text)
        print(f"# {count} projects; add --write to save to {CONFIG_DIR / 'projects.toml'}", file=sys.stderr)
        return 0
    dest = CONFIG_DIR / "projects.toml"
    if dest.exists() and not force:
        print(f"{dest} already exists; not overwriting it (add --force, or print with no --write)", file=sys.stderr)
        return 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".toml.tmp")
    tmp.write_text(text)
    tmp.replace(dest)
    print(f"wrote {count} projects to {dest}", file=sys.stderr)
    return 0


def warm_thumbs() -> None:
    for p in load_manifest()["projects"]:
        art = find_art(p)[0]
        try:
            if art:
                thumbnail(art, 960)
            sp = shot_path(p)
            if sp:
                thumbnail(sp, 1280)
        except (OSError, subprocess.SubprocessError):
            pass


PORT_BUSY = 3  # exit code when the port is taken; Service.qml relies on it


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=int(os.environ.get("FOLIO_PORT", 7316)))
    sub.add_parser("check")
    sh = sub.add_parser("shots")
    sh.add_argument("ids", nargs="*")
    sc = sub.add_parser("scan", help="a starter list from your project folders")
    sc.add_argument("roots", nargs="*", help=f"folders to look in (default: {' '.join(SCAN_ROOTS)})")
    sc.add_argument("--write", action="store_true", help="save to ~/.config/folio/projects.toml")
    sc.add_argument("--force", action="store_true", help="with --write, replace an existing list")
    a = ap.parse_args()
    if a.cmd == "scan":
        return scan_cmd(a.roots, a.write, a.force)
    if a.cmd == "check":
        lib = library()
        lib["status"] = statuses()
        print(json.dumps(lib, indent=2))
        return 0
    if a.cmd == "shots":
        return shots(a.ids)
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        # The Omarchy plugin reads this code as "someone else is serving" and
        # checks again later instead of restarting in a loop.
        print(f"port {a.port} is already in use", file=sys.stderr, flush=True)
        return PORT_BUSY
    threading.Thread(target=statuses, daemon=True).start()  # warm the status cache
    threading.Thread(target=warm_thumbs, daemon=True).start()  # first paint should not wait on magick
    print(f"folio on http://127.0.0.1:{a.port}/{'  (dry run: launches are printed, not run)' if DRY_RUN else ''}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
