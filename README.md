# Zero-Bot

A modular Discord bot built with `discord.py` 2.x, organized around a
cog-per-feature architecture with a few larger features (RPS, Hangman,
Birthdays, Music) split into their own model/controller modules. Commands
are hybrid (`discord.ext.commands.hybrid_command`) — usable as both slash
commands and prefix commands. Config (prefix, moderator role, birthday
channel) is per-guild, backed by a SQLite database.

## Features

- **Moderation** — kick/ban/unban, role add/remove (`/addrole`, `/rr`),
  invite generation, prefix changes, all gated to either Discord's own
  relevant permission (e.g. `kick_members`), the server owner, or a
  per-guild moderator role set via `/setmodrole` (`cogs/mods.py`,
  `cogs/admin.py`, `utils.py`). If no moderator role has been set for a
  guild, gated commands fall back to admin-only.
- **Music** — join/leave a voice channel, play by search or URL (YouTube
  playlists supported, capped at `MAX_PLAYLIST_SONGS`), queue management
  (view/remove/shuffle), loop single track or whole queue, pause/resume/skip,
  save/load/list/delete personal playlists, and an idle/empty-channel
  auto-disconnect timer (`music/`, `cogs/music.py`, `yt-dlp`-backed).
- **Games** — Rock Paper Scissors and Hangman, each implemented as its own
  model/controller pair (`rps/`, `hangman/`, `cogs/games.py`).
- **Birthdays** — per-server birthday tracking (`/birthday add|remove|check|set_channel`)
  with a daily background task that checks for birthdays and posts a
  greeting to a configured channel (`birthday/`, `cogs/birthday.py`,
  `cogs/listeners.py`).
- **`/help`** — hybrid slash command that groups commands by cog and filters
  the list down to what the invoking user can actually run, ephemeral
  responses (`cogs/commands.py`).
- **Hot-reloadable cogs** — load/unload/reload extensions at runtime without
  restarting the bot, owner-only (`cogs/admin.py`).
- **Misc commands** — OwO-text conversion, "yo mama" insults, apologies, and
  other small fun commands (`cogs/commands.py`).
- **Background tasks** — rotating bot status and the birthday check loop,
  both built on `discord.ext.tasks` (`cogs/listeners.py`).
- **Web admin dashboard** (`dashboard/`) — separate Flask app, Discord
  OAuth2 login, lets a guild admin edit prefix/moderator role/birthday
  channel through a form instead of slash commands. See
  [Web dashboard](#web-dashboard) below.

## Architecture

Cogs are auto-discovered and loaded from the `cogs/` directory on startup
(`main.py`). Config is environment-driven via `python-dotenv`, with a
`DEBUG` flag switching between `settings_files/development.py` and
`settings_files/product.py` (`settings.py`); debug mode also loads
`.env.debug` and, if `DEV_GUILD_ID` is set, syncs slash commands to a single
guild instantly instead of waiting on Discord's global-sync propagation.
Per-guild config (prefix, moderator role, birthday channel) lives in a
SQLite database via SQLAlchemy (`db.py`) — `DATABASE_URL` can point at any
SQLAlchemy-supported backend (e.g. Postgres) with no code changes. Larger
features (RPS, Hangman, Birthday, Music) follow a lightweight
model/controller split so game/feature state logic is decoupled from the
Discord command layer.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your bot token (dashboard vars optional)
python main.py
```

Music playback also needs `ffmpeg` and [Node.js](https://nodejs.org) (20+)
on `PATH` — current `yt-dlp` uses it to solve YouTube's player challenges.

`DISCORD_TOKEN` is the only required value for the bot itself. Prefix and
moderator role are **per-guild**, not set in `.env` — once the bot is in a
server:

- `/setmodrole <role>` (admin-only) sets that guild's moderator role. Guilds
  that never run this fall back to admin-only for gated commands.
- `.changeprefix <prefix>` (mod/owner-only) changes that guild's prefix from
  the default `.`.

## Web dashboard

`dashboard/app.py` is a separate Flask process that lets a guild admin log
in with Discord OAuth2 and edit prefix/moderator role/birthday channel
through a form, instead of running the equivalent slash commands. It shares
the bot's database (`db.py`) and needs its own env vars from
`.env.example` (`DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`,
`DASHBOARD_REDIRECT_URI`, `FLASK_SECRET_KEY` — from the Discord Developer
Portal's OAuth2 tab). Run it with:

```bash
python dashboard/app.py
```

It serves HTTPS automatically if `dashboard/certs/cert.pem` /
`dashboard/certs/key.pem` exist (self-signed cert for a private network),
otherwise falls back to plain HTTP for local testing against a
`http://localhost` redirect URI.

## Tech used / practiced

Python, `discord.py` (hybrid slash + prefix commands), `python-dotenv`,
SQLAlchemy (SQLite by default, swappable), Flask + Discord OAuth2,
`yt-dlp`, decorators, per-guild config, background task loops.
