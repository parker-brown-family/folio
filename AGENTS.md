# Folio: agent notes

Folio shows a person's projects as cards, one per project, opened from the
Omarchy app launcher. A standard-library Python server on `127.0.0.1:7316`
(run by the Omarchy shell as a service plugin, or by the systemd user unit
`folio.service`) serves `static/` and launches things on the
person's desktop when they click.

If `AGENTS.local.md` exists beside this file, read it too: it holds notes about
this machine that are not part of the project.

## Where things are

- `folio.py`: the server. Enrichment (git, logo, theme wallpaper, live status),
  the launch endpoint, `scan` (a starter list), `shots` (headless screenshots).
- `~/.config/folio/projects.toml`: the person's list, never committed.
  `examples/projects.toml` is the shelf shown without one, and documents every
  field. `FOLIO_MANIFEST` overrides both.
- `~/.config/folio/config.toml`: where Terminal and Agent open (`[launch]
  terminal = auto|terminal-delight|omarchy`, `agent = omarchy|<command>`).
- `skills/stock-folio/SKILL.md`: how an agent fills a person's list.
- `static/`: the page, fonts (Federo, IBM Plex Sans, OFL), the icon.
- `manifest.json` + `Service.qml`: the Omarchy service plugin (id
  `brownfamilysports.folio`). `omarchy plugin add <repo>` clones this whole repo
  into `~/.config/omarchy/plugins/brownfamilysports.folio/`; the shell then runs
  `folio.py serve` and stops it on disable. `folio.py` exits 3 (`PORT_BUSY`)
  when the port is taken, and the plugin waits a minute rather than restarting.
  Omarchy refuses a plugin folder with any symlink in it, so `CLAUDE.md` is a
  one-line `@AGENTS.md` import, not a link. Run `omarchy plugin validate .`.
- `install.sh`: installs or removes the systemd service and the launcher entry;
  `install.sh launcher` adds only the launcher entry (the plugin route).
- `test_folio.py`: `python3 -m unittest -v test_folio`. Runs on a throwaway
  fixture in dry-run mode; it never reads a real list.

## Rules that matter here

- **Never click a launch button to test.** It opens a window on the person's
  desktop. Run with `FOLIO_DRY_RUN=1` on another port; `/api/open` then returns
  the command it would have run. Screenshots go through headless Chromium with
  `WAYLAND_DISPLAY` unset; `FOLIO_THEME=<name>` renders in another theme.
- `/api/open` takes a project id and an action, never a URL or a command. Every
  URL it opens comes from the list. It refuses any request whose
  `Origin`/`Sec-Fetch-Site` is not Folio's own page, because any web page can
  POST to loopback. Keep both properties.
- Terminal Delight: Folio sends `request-tab` to the window's control socket and
  the person presses Enter there. `adopt` is refused on every live window and
  must not come back. A window that answers anything but `queued` is reported,
  never replaced by a second window.
- Unknown is not zero: `git: null` means no checkout, a missing `status` means
  not checked yet. The page draws these as unknown, never as "0" or "down".
- **Nobody's real list is ever committed**, and nothing in the repository names
  private projects. `scripts/check-public.sh` fails on any string from the
  person's own list.
- Colour comes from the running Omarchy theme; each card wears its own theme's
  wallpaper and accent (a list of themes is tried in order). Federo for style and
  buttons, Plex for content and numbers.

## Restart after editing

```bash
systemctl --user restart folio.service
```

The page (`static/`) needs only a reload; the list is reread on every request.
