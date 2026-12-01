#!/usr/bin/env bash
# Refuse to publish if any file Folio would ship mentions a project from the
# person's own list. Usage: scripts/check-public.sh [DIR]  (default: git ls-files)
# Exit 0 clean, 1 a match (each printed), 2 could not check.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec python3 -I - "${1:-}" <<'PY'
import os, re, subprocess, sys, tomllib
from pathlib import Path
from urllib.parse import urlparse

root = Path(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else None
own = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "folio" / "projects.toml"
if not own.is_file():
    print(f"no {own}: nothing private to look for", file=sys.stderr)
    sys.exit(0)
mine = tomllib.loads(own.read_text())
example = tomllib.loads(Path("examples/projects.toml").read_text())

def words(p):
    out = set()
    for k in ("id", "name"):
        if isinstance(p.get(k), str):
            out.add(p[k])
    for url in [p.get("site")] + [l.get("url") for l in p.get("links", []) if isinstance(l, dict)]:
        if isinstance(url, str) and urlparse(url).hostname:
            out.add(urlparse(url).hostname)
    if isinstance(p.get("path"), str):
        out.add(Path(p["path"]).name)
    if isinstance(p.get("repo"), str):
        out.add(p["repo"])
        out.add(p["repo"].split("/")[-1])
    return {w for w in out if len(w) >= 5}

public = set().union(*(words(p) for p in example.get("project", [])))
# Words that are ordinary in a public README even though they name something on
# the list: the code host, the account, and plain English words used as ids.
public |= {"brownfamilysports.com", "parker-brown-family", "github.com", "skills", "parker"}
public_low = {w.lower() for w in public}
needles = sorted({w for w in set().union(*(words(p) for p in mine.get("project", []))) if w.lower() not in public_low}, key=len, reverse=True)

if root:
    files = [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]
else:
    files = [Path(f) for f in subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True).stdout.split()]
hits = 0
for f in files:
    try:
        text = f.read_text(errors="ignore")
    except OSError:
        continue
    low = text.lower()
    for n in needles:
        i = low.find(n.lower())
        if i >= 0 and not re.match(r"[\w-]", low[i + len(n):i + len(n) + 1] or " ") and not re.match(r"[\w-]", low[i - 1:i] if i else " "):
            print(f"{f}: mentions {n!r} from your own list")
            hits += 1
print(f"checked {len(files)} files against {len(needles)} private names: {'clean' if not hits else f'{hits} matches'}", file=sys.stderr)
sys.exit(1 if hits else 0)
PY
