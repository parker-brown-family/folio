---
name: stock-folio
description: "Fill a person's Folio shelf: find every project they work on, the site each one serves, its repo and its checkout, check which sites are live, and write ~/.config/folio/projects.toml. Use when someone says \"set up Folio\", \"stock my Folio\", \"add my projects to Folio\", \"Folio is showing the example shelf\", or asks for a launcher of their projects."
---

# Stock a Folio shelf

Folio is a launcher on Omarchy that shows each project as a card: its site, its
GitHub repo, its local checkout, and whether the site is answering. It reads one
file, `~/.config/folio/projects.toml`. Your job is to write that file well: a
person should recognise every card and miss none of the projects they open every
week.

`folio scan --write` already makes a plain list from git checkouts. Do better
than the scan on the three things it cannot judge: **which projects matter, what
each one is called, and which site belongs to which repo.**

## 1. Find the projects

- Start from the scan: `python3 folio.py scan` prints a list without saving it.
- Look where the person actually works, not only `~/Work`: ask, or read their
  shell history and recent directories. A project can be a repo, a folder of
  documents, or a site with no repo at all.
- Leave out forks of other people's projects, scratch clones, worktrees and
  archived experiments, unless the person says otherwise.

## 2. Match sites to repos

A site is the card's Play button, so get it right.

- Read what each checkout says: `CNAME`, `package.json` `homepage`, deploy
  configs (`wrangler.toml`, `fly.toml`, `vercel.json`, a Caddyfile, CI deploy
  steps), the README's first links.
- Check each candidate live: `curl -s -o /dev/null -w '%{http_code} %{redirect_url}' <url>`.
  A 200 is live; a redirect to a login page means it sits behind a login, so set
  `access = "gated"`; anything else, say so to the person rather than dropping it.
- One repo can serve several sites, and one site can draw on several repos. Put
  the main one in `site` and the rest in `links`.

## 3. Write the list

- Field meanings are at the top of `examples/projects.toml` in the Folio
  repository. Only `id`, `name` and `shelf` are required.
- Name projects the way the person says them, not by the folder name.
- `tagline`: one plain sentence a stranger understands. No marketing.
- Shelves: three to six, grouped the way the person thinks (products, clients,
  research, tools, home), each with a one-line `blurb`.
- `theme`: an Omarchy theme per card, so each card wears its wallpaper. Use the
  person's own themes first where they have them, with a stock fallback:
  `theme = ["their-theme", "nord"]`.
- `featured`: four to eight cards for the big panel at the top.
- Leave a field out rather than guessing it. An absent site is shown as "no
  site", which is true; a wrong site is a broken Play button.

## 4. Hand it over

- Write `~/.config/folio/projects.toml`. If one exists, show the person what you
  would change before replacing it.
- Validate it: `python3 -c "import tomllib; tomllib.load(open('$HOME/.config/folio/projects.toml','rb'))"`.
- Folio rereads the file on every request, so a reload of the page shows it.
- Tell the person which sites were down or behind a login, and anything you
  left out on purpose.

## Never

- Never put tokens, passwords or private notes in the file. It holds names,
  addresses and folders only.
- Never publish the person's list. It describes their private work; it lives in
  `~/.config/folio/` and nowhere else.
