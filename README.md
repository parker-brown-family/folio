# Folio

Every project you work on, as a card, the way a game library shows games. Each
card carries the project's site, its GitHub repo and its folder on your machine,
says whether the site is answering, and opens any of them in one click. It runs
on [Omarchy](https://omarchy.org) and wears whatever theme you are running.

![Folio's shelf in the Praus theme](docs/img/shelf-praus.webp)

- **Play** opens the site as an Omarchy web app window.
- **Repo** opens it on GitHub.
- **Terminal** opens the project's folder in your terminal.
- **Agent** starts your coding agent there: Omarchy's default agent, or one you
  name. With [Terminal Delight](https://terminal-delight.brownfamilysports.com),
  both open as a tab in the window you already have, after you press Enter on
  its question. Nothing outside the window can open a tab there without you.
- **Add to the app launcher** gives any one project its own entry in Omarchy's
  launcher.

Each card wears an Omarchy theme's wallpaper and colour. Sites behind a login
say so instead of claiming to be live, and anything Folio cannot know (a project
with no folder here, a site not checked yet) says that rather than showing a
zero.

## Install

Folio is an Omarchy service plugin. Add it, and the shell keeps it running on
`http://127.0.0.1:7316/` (standard library Python, nothing else to install):

```bash
omarchy plugin add https://github.com/parker-brown-family/folio --enable
```

Then put **Folio** in the app launcher:

```bash
~/.config/omarchy/plugins/brownfamilysports.folio/install.sh launcher
```

`omarchy plugin update brownfamilysports.folio` updates it, and
`omarchy plugin remove brownfamilysports.folio` removes it.

Or run it without the shell, as its own systemd user service, from a clone:

```bash
git clone https://github.com/parker-brown-family/folio ~/Work/folio && ~/Work/folio/install.sh
```

If both are installed, the plugin sees the port is taken and leaves it to the
service. `./install.sh uninstall` removes the service and the launcher entry.

To put Folio on a key, add a line to `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + CTRL + ALT + SHIFT + F", "Folio", { webapp = "http://127.0.0.1:7316/", focus = true })
```

## Your shelf

Until you have a list, Folio shows an example shelf. Make yours one of three ways:

```bash
python3 ~/.config/omarchy/plugins/brownfamilysports.folio/folio.py scan --write
```

The scan finds every git checkout in your project folders and reads what each
says about itself (its GitHub remote, the first sentence of its README, a site
in `CNAME`, `package.json`, `Cargo.toml` or `pyproject.toml`). It leaves out
what it cannot read rather than guessing.

Or ask your coding agent to follow [`skills/stock-folio/SKILL.md`](skills/stock-folio/SKILL.md):
it finds the sites that go with each repo, checks which are live, names projects
the way you do and groups them into shelves.

Or write `~/.config/folio/projects.toml` by hand, starting from
[`examples/projects.toml`](examples/projects.toml), which explains every field.
Folio rereads it on every page load. It stays on your machine.

## Where Terminal and Agent open

By default they follow your Omarchy choices: your default terminal, and the
agent `omarchy default agent` names. To pin them, write
`~/.config/folio/config.toml`:

```toml
[launch]
terminal = "terminal-delight"   # auto | terminal-delight | omarchy
agent = "claude"                # omarchy | any command
```

## Keys

| Key | Does |
|---|---|
| `/` | search |
| arrows | move between cards |
| Enter | the project's page |
| `p` / `g` / `t` / `a` | Play, GitHub, Terminal, Agent on the focused card |
| `[` `]` | previous / next featured project |
| Esc | close, or clear the search |

![The project page](docs/img/project-page.webp)

## How it is built

`folio.py` serves `static/` on loopback and does the launching. `Service.qml`
is the plugin: it starts `folio.py`, restarts it with a growing delay if it
crashes, waits if something already serves the port, and stops it when the
plugin is disabled. The page can only
name a project and an action; every address it opens comes from your list, and a
launch request from any other page is refused. Folio answers only connections
from your own user account and only to its own address (so another account on
the machine, or a web page using DNS rebinding, gets nothing). It cannot be
framed by another page, and the logos and pictures it serves run no script. `python3 folio.py shots`
photographs public sites for the project pages, headless. Tests:
`python3 -m unittest -v test_folio`.

Fonts: Federo and IBM Plex Sans, both under the SIL Open Font License
(`static/fonts/OFL-*.txt`).

![The same shelf in Tokyo Night](docs/img/shelf-tokyo-night.webp)
