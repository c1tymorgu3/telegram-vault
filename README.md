<div align="center">
  <img src="static/logo-mark.png" alt="Telegram Vault" width="360">

  # Telegram Vault

  **LLM-assisted Telegram OSINT tool · by c1tymorgu3**

  [![CI](https://github.com/c1tymorgu3/telegram-vault/actions/workflows/ci.yml/badge.svg)](https://github.com/c1tymorgu3/telegram-vault/actions/workflows/ci.yml)
  [![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)
  ![Python](https://img.shields.io/badge/Python-3.12-blue?style=flat-square&logo=python)
  ![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi)
  ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Async-336791?style=flat-square&logo=postgresql)
  ![Telethon](https://img.shields.io/badge/Telethon-1.46%2B-2CA5E0?style=flat-square&logo=telegram)

  *Reads every message in your chats, keeps it in a searchable archive, and turns it into briefs where every claim carries its message id.*
</div>

---

## What it does

A userbot sits on one Telegram account and writes every message it sees into a
database. A web panel reads that database: search, per-sender profiles, charts,
CSV export. The account never sends anything.

Every two hours the new messages are grouped per chat and pulled into a JSON
record: sectors in play, what people asked for, who was active. At midnight those
records become one daily brief. Each claim carries the message ids it came from,
and those ids are checked against the archive before the brief is saved. If the
model invents a citation, the count on the card shows the shortfall.

Ask for a profile of a Telegram id and the model reads that account's own
messages: sectors it worked in and when, what it said about itself, what it only
repeated from others. Nothing is generated until you press the button, and the
result is cached for a day.

`LLM_PROVIDER` in `.env` picks between opencode, OpenRouter, OpenAI, DeepSeek,
Groq or any OpenAI-compatible endpoint.

---

## Screenshots

Every message, deleted ones included.

<img src="static/screenshot_log.png" alt="Live archive" width="100%">

Two-hour segments, reduced to a daily brief.

<img src="static/screenshot_digest.png" alt="Digest" width="460">

Sector history, self-disclosed facts and hearsay for any Telegram id.

<img src="static/screenshot_dossier.png" alt="Actor dossier" width="260">

Velocity, active senders, deletion rate.

<img src="static/screenshot_dash.png" alt="Dashboard" width="100%">

---

## Installation

Use Python 3.12, not 3.13 or 3.14. `pydantic-core` and `asyncpg` have no wheels
there and the build fails without a C toolchain.

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

For a local run, point the database at SQLite and turn off HTTPS-only cookies:

```env
DATABASE_URL=sqlite+aiosqlite:///./telegramlogs.db
DASHBOARD_PASSWORD=pick-something-long
SESSION_SECRET=replace-with-32-random-characters
SESSION_HTTPS_ONLY=0
```

That last line matters on `http://127.0.0.1`. With the default `1` the browser
never sends the session cookie back, and every page bounces to `/login`.

`DASHBOARD_PASSWORD` must be at least 12 characters and `SESSION_SECRET` at
least 32; anything shorter (or the shipped defaults) and startup stops with an
error. Generate the secret with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

Then `start.bat`, or both processes by hand:

```bat
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
.venv\Scripts\python.exe bot.py
```

On a server the steps are the same with `python3 -m venv venv`. `API_ID` and
`API_HASH` come from [my.telegram.org](https://my.telegram.org). Create the
database once, then fill `.env`:

```sql
CREATE DATABASE vault;
```

```env
API_ID=1234567
API_HASH=your_api_hash
DATABASE_URL=postgresql+asyncpg://vault:pass@localhost/vault
DASHBOARD_PASSWORD=pick-something-long
SESSION_SECRET=replace-with-32-random-characters
INTERNAL_TOKEN=shared-token-for-internal-calls
```

`INTERNAL_TOKEN` is the shared secret the internal broadcast endpoint expects in
the `X-Internal-Token` header; leave it empty on a single-process local run and
set it whenever the panel and the bot are separate processes. `.env.example`
lists the remaining variables with comments.

Run both processes under a supervisor (`systemd`, `tmux`, `screen`). The first
login is a one-time interactive step through `login_once.py`; after that the
session file is reused and `ALLOW_NEW_LOGIN=0` keeps it that way.

Chart.js is vendored in `static/vendor/`, so the panel needs no internet access.

---

## Tests

```bat
.venv\Scripts\python.exe -m pytest tests -q
```

The suite runs offline: HTTP calls go through a mock transport and the database
is a temporary SQLite file, so no API key and no Telegram session is needed. CI
runs `ruff check .`, `bandit`, `pip-audit --strict` and the same pytest command
on every push.

---

## Migrations

`migrations/` holds the scripts that bring an existing database up to the
current schema; a fresh install gets it from `Base.metadata.create_all()` at
startup. Run the scripts in filename order, with a backup taken first.

`messages.reply_to_message_id` came late, so older rows have no quote link. The
listener fills it from now on; to recover what Telegram still holds, run the
scan once — it walks each chat down to your oldest archived message and only
writes what it finds:

```bash
.venv/bin/python -m scripts.backfill_replies --dry-run   # say only
.venv/bin/python -m scripts.backfill_replies             # write
```

It opens a copy of the session file, so the listener can keep running.

---

## Second account for one chat

The listener archives only what its own account can see. When one group is out
of reach, run a second `bot.py` with another session on the same database and
narrow it down so the rest of that account stays out of the archive:

```bash
SESSION_NAME=sessions/other ARCHIVE_CHAT_IDS=-1002728819363 .venv/bin/python bot.py
```

`ARCHIVE_CHAT_IDS` is a comma-separated allowlist: messages, edits, deletions,
the dialog sync and the startup backfill all skip everything else. Empty (the
default) keeps the single-account behaviour. Pass the same two variables when
you run a script against that account, otherwise `config` picks the default
session from `.env`.

The startup backfill only closes gaps in chats that already have rows, so a
brand-new chat needs one history pull:

```bash
.venv/bin/python -m scripts.backfill_chat_history --chat-id -1002728819363
```

## Ban safety

A listener is not banned for reading. It is banned for looking like a fleet, and
every rule below is enforced in `bot.py`.

One account, one `api_id`, one egress IP. Telegram clusters accounts that share
an `api_id` and an IP address, so when one gets flagged the rest go with it. Use
`ACCOUNT=alt1` with `API_ID_ALT1` / `API_HASH_ALT1`, one `SESSION_NAME` and one
`PROXY` per account.

One process per session. `AuthKeyDuplicatedError` means two processes touched the
same `.session`, and Telegram revokes the key on the spot. `bot.py` takes a file
lock and refuses to start a second copy.

No automatic login. Repeated code requests sit on the list of number-level ban
triggers. `ALLOW_NEW_LOGIN=0` is the default; set it to `1` only for one
deliberate first run.

Real client identity. `DEVICE_MODEL`, `SYSTEM_VERSION` and `APP_VERSION` are
filled in; the stock `Telethon` banner is an easy fingerprint.

No per-message API calls. Entities come from the update cache, startup reads at
most 100 dialogs, and `catch_up` is off, so a restart does not replay a backlog.

Slow polling. Delivery runs on a 50 to 60 second randomised dialog poll, about
1,500 requests a day, with exponential backoff on `FloodWait`.

Let a cold number live normally for a week or two before attaching a userbot.

`bot.py` never sends, joins or invites. Read-only is the whole point.

---

## Project structure

```text
├── app.py              # FastAPI app and routers
├── bot.py              # Telethon userbot listener
├── digest.py           # segment extraction and daily reduce
├── profiles.py         # actor dossiers
├── llm.py              # provider switch, JSON calls, retries
├── daily_digest.py     # cron entry point, 00:00 TRT
├── config.py           # environment variables loader
├── database.py         # SQLAlchemy ORM models
├── timeutil.py         # UTC/TRT conversion and day boundaries
├── seed_demo.py        # synthetic archive for local runs
├── seed_recent.py      # last six hours of synthetic messages
├── start.bat           # multi-process launcher
├── routes/             # auth, messages, dashboard, websocket, digest, profiles
├── middleware/         # security headers
├── migrations/         # schema migration scripts
├── tests/              # pytest suite (offline)
├── templates/          # Jinja2 HTML views
├── static/             # assets (CSS, JS, logo, screenshots)
├── ruff.toml           # lint configuration
└── .github/workflows/  # CI (ruff, bandit, pip-audit, pytest)
```

---

## License

MIT, see [LICENSE](LICENSE).

---

<div align="center">
  <br>
   <a href="https://github.com/c1tymorgu3">github.com/c1tymorgu3</a>
</div>
