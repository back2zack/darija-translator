# Darija Translator

A personal web app that translates between Moroccan Darija and another language
(German, French, English, Spanish, Italian or Dutch), so people who speak
different languages can talk to each other.

Pick your language at the top of the page. Then you speak that language or Darija
into the microphone (or type), and the app writes down
what was said, translates it into the other language and reads the translation aloud.
Speech-to-text, translation and text-to-speech all use Google Gemini.
Darija is shown in Arabic script and in Latin letters (Arabizi).

## What you need

- **Python 3.11 or newer** — check with `python --version`
- **Git** — check with `git --version`
- (optional) **VS Code** as editor

All commands below are for **PowerShell** on Windows.

## First-time setup (do this once)

1. Open PowerShell, download the project and go into its folder:

   ```powershell
   git clone https://github.com/back2zack/darija-translator.git
   cd darija-translator
   ```

2. Create a virtual environment (a private Python install just for this project,
   stored in the `.venv` folder):

   ```powershell
   python -m venv .venv
   ```

3. Activate it:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

   Your prompt now starts with `(.venv)`. That means Python commands use the
   project's own environment.

   > **Error "running scripts is disabled on this system"?**
   > Windows blocks scripts by default. Allow them for your user account (one time):
   > ```powershell
   > Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   > ```
   > Answer `Y`, then run the activate command again.

4. Install the libraries the app needs (listed in `requirements.txt`):

   ```powershell
   python -m pip install -r requirements.txt
   ```

   > Use `python -m pip`, not just `pip`: on this PC, Windows' Application Control
   > blocks `.venv\Scripts\pip.exe`, but `python -m pip` does the same and works.

5. Create your secrets file by copying the example:

   ```powershell
   Copy-Item .env.example .env
   ```

   Open `.env` (in VS Code or Notepad) and put your Gemini API key after
   `GEMINI_API_KEY=`. Get a key at <https://aistudio.google.com/apikey>.
   `GEMINI_MODEL` can stay empty: the app then uses `gemini-3.5-flash-lite`.
   **Never** share or commit this file.

6. Optional: the database. With `DATABASE_URL` (a Postgres connection string, e.g. from
   Supabase: project → **Connect** → **Session pooler**) the daily limits are counted in
   the database and survive restarts. The app creates its tables itself when it starts.
   Without it, the app counts in memory.

7. Optional: user accounts. With `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` (Supabase:
   **Project Settings → API Keys**, the *publishable* key, never the secret one) everyone
   logs in with their own account (email + password) instead of the family password.
   The page shows its own login form; usage is counted per user.

   Protection against fake accounts and bots (set up in Supabase → Authentication):
   - **Sign In / Providers → Email → Confirm email** on: a new account works only after
     clicking the link in the email. **URL Configuration → Site URL** must be the app's
     address (`http://localhost:8000` locally, the Render address online), because the
     link leads there. Supabase's built-in email is for testing only (few emails, only
     to your own team); for real users connect your own email service (SMTP).
   - **CAPTCHA** (Cloudflare Turnstile) at login and sign-up: put the public site key
     into `TURNSTILE_SITE_KEY` and the secret key into **Attack Protection → Enable
     Captcha protection** (provider Turnstile). For local tests Cloudflare has test keys
     that always pass (see `.env.example`); online you need your own (free) keys.
     The two must be switched on together: a site key without Supabase's CAPTCHA works,
     but Supabase's CAPTCHA without a site key blocks every login.

## Run the app (every time)

In PowerShell, inside the project folder:

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn backend.main:app --reload
```

Or press **F5** in VS Code to start it with the debugger.

When you see `Uvicorn running on http://127.0.0.1:8000`, open your browser at:

- <http://localhost:8000> — the translator page
- <http://localhost:8000/health> — should show `{"status":"ok"}`

`--reload` restarts the server automatically when you change a code file.

**To stop the server:** click in the PowerShell window and press `Ctrl + C`.

## Translate

On <http://localhost:8000> you see three views: **Talk**, **Face to face** and **Phrases**.

- **Language picker** (top): choose the language that is not Darija, e.g.
  Français. The page's buttons and messages switch to that language, and the
  browser remembers the choice.
- **Two big buttons:** blue is always the chosen language, yellow is always Darija
  (الدارجة). Press the one for the language you speak, talk, and press it again to finish.
  The browser asks for microphone permission the first time (allow it).
- The app writes down what was said, translates it into the other language and
  shows it as a large card: the original small, the translation big. Darija is shown
  in Arabic script with the Latin spelling (Arabizi) below. Older turns stay above it
  (on a computer: in the list on the right).
- **Sound button** (top right): the translation is read aloud after each turn.
  The button with the five bars replays it. Switch the sound off to save the
  text-to-speech quota.
- **Moon button** (top right): light or dark. Until you press it, the page follows
  your system.
- **Typing instead of speaking:** the small field at the bottom. The small button
  in it (e.g. **FR**) chooses the language you type in.
- **Phrases:** press the star on a translation to keep it. In the Phrases view you can
  give it a topic, play it, or show it on the whole screen. Phrases are saved only
  in this browser.
- If a translation fails, the text stays and you can press **Try again**. The conversation
  is not saved: reloading the page starts a new one.

A turn usually takes a few seconds (listen ~3 s, translate ~2–5 s, voice ~3 s).
The microphone only works on `http://localhost` or `https://` addresses.

The text-to-speech model and voice are set in `.env` (`GEMINI_TTS_MODEL`,
`GEMINI_TTS_VOICE`), so you can try another one without changing code (restart
the server after changing `.env`). The server keeps the audio of sentences it
already read aloud in memory, so replaying them costs no quota (lost on restart).

The instructions sent to Gemini are in `backend/resources/gemini_prompt.txt`
(translation), `backend/resources/gemini_transcribe_prompt.txt` (speech-to-text)
and `backend/resources/gemini_tts_style_de.txt` / `gemini_tts_style_ary.txt`
(how to speak, per language). You can edit them without restarting the server.

The server window shows how long each Gemini call took, e.g.
`INFO: transcribe: 3.1 s (ok, 224 KB audio)`, `INFO: translate: 2.4 s (ok)` and
`INFO: speak: first sound 1.8 s, all 4.0 s (ok, 180 KB audio)`.

## Use it online (Render)

The app can run on [Render](https://render.com) (free plan), so phones can open it from
anywhere over `https://` (phones only allow the microphone on https).

**Before it goes online it needs a login**, because the address is public and every
request uses your Gemini key. Either user accounts (step 7 above: set `SUPABASE_URL` and
`SUPABASE_PUBLISHABLE_KEY`; then `FAMILY_PASSWORD` is not used) or the family password:

- `FAMILY_PASSWORD`: one shared password. The browser shows its own login box once;
  type any username and this password. Empty = no password (only for your own computer).
  Use only letters A–Z, digits and simple symbols: umlauts (ä, ö, ü, ß) never match.
- `DAILY_REQUEST_LIMIT`: at most this many `/api/...` calls per day for everyone together
  (default 300). Above it the page says "Tageslimit erreicht". The count starts again at
  midnight (UTC). With `DATABASE_URL` it is kept in the database (table `usage_events`:
  when, who, what; never the text or the audio), otherwise in memory, where a restart
  also resets it.
- `DAILY_SPEAK_LIMIT`: an extra, smaller limit for text-to-speech only (default 100),
  because the voice is the most expensive call. When it's reached, translating still
  works, only without sound. A speak call counts towards both limits.
- **With user accounts** each user also has their own daily limits, by plan:
  `FREE_DAILY_LIMIT` / `FREE_SPEAK_LIMIT` (default 30 / 10) and `PREMIUM_DAILY_LIMIT` /
  `PREMIUM_SPEAK_LIMIT` (default 600 / 200). The two limits above then only guard the
  whole app (defaults 1000 / 300). A new user gets the plan `free` on their first call.
  To give someone premium: Supabase → Table Editor → `profiles` → change `plan` to
  `premium` (find the user's id under Authentication → Users).
- `/health` is never protected: Render uses it to check that the app is alive.

To try the password locally, put `FAMILY_PASSWORD=test` in `.env` and restart the server.

**Render settings** (New → Web Service → this GitHub repo):

| Field | Value |
|---|---|
| Region | Frankfurt (EU Central) |
| Branch | `main` |
| Runtime | Python 3 (the version comes from `.python-version`) |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn backend.main:app --host 0.0.0.0 --port $PORT` |
| Instance Type | Free |
| Health Check Path | `/health` (under Advanced) |
| Environment | `GEMINI_API_KEY`, `DATABASE_URL`, and either `SUPABASE_URL` + `SUPABASE_PUBLISHABLE_KEY` (accounts) or `FAMILY_PASSWORD` (type them in Render yourself, never commit them) |

Good to know: on the free plan the app sleeps after 15 minutes without visitors, and the
first visit then waits about a minute. Every merge into `main` deploys again automatically.

## The API (for phone apps and other clients)

Everything the page does goes through a small HTTP API. Apps use the **versioned**
addresses, `/api/v1/...`; a later incompatible change would become `/api/v2` while
installed apps keep working. (The web page uses the same routes at `/api/...`.)

| Route | What it does |
|---|---|
| `GET /api/v1/config` | how to log in: `{"auth": "accounts", ...}` or `{"auth": "family"}` |
| `GET /api/v1/languages` | the supported languages |
| `GET /api/v1/me` | the user's plan, today's use and limits (doesn't count as a call) |
| `POST /api/v1/transcribe` | speech → text (form data: `audio`, `language`) |
| `POST /api/v1/translate` | text → text (`{"text", "source", "target"}`) |
| `POST /api/v1/speak` | text → speech, streamed audio (`{"text", "language"}`) |

With accounts, every call except config and languages needs the user's Supabase login
token: `Authorization: Bearer <access token>`. Errors come as
`{"detail": {"kind": "...", "message": "..."}}` (kinds in `backend/errors.py`).
The full, clickable documentation is at `http://localhost:8000/docs` while the app runs.

## Usage report

How much each user used this month, from the database (needs `DATABASE_URL`):

```powershell
python -m backend.report
```

Add a month to see another one: `python -m backend.report 2026-12`. It shows calls,
minutes of audio and characters per user. The cost column stays empty until the
provider's prices are filled in at the top of `backend/report.py`.

## Run the tests

```powershell
python -m pytest
```

The tests use a fake translator, transcriber and synthesizer, so they don't call Gemini
and don't need a key. They never use the database in `.env`: the database tests make a
temporary SQLite database in memory.

## Project layout

```
backend/
  main.py          the web server (FastAPI) and its routes
  access.py        who may call the API (accounts or family password) + daily limits
  auth.py          checks the login token of a user account (Supabase Auth)
  usage.py         counts each API call for the daily limits (database or memory)
  db.py            the connection to the database (DATABASE_URL)
  migrate.py       brings the database tables up to date when the app starts
  config.py        settings read from .env
  languages.py     the list of supported languages (add a language here)
  errors.py        the error kinds the API sends to the page
  models.py        the request / result data shapes
  providers/       one module per AI provider, holding all its services
                   (base.py = the interfaces, gemini_provider.py = Gemini
                    translation + speech-to-text + text-to-speech,
                    cache.py = keeps read-aloud audio in memory)
  resources/       the prompts (instructions) for Gemini
frontend/
  index.html       the web page
migrations/        table changes for Alembic, one numbered file each
alembic.ini        Alembic settings (python -m alembic upgrade head)
tests/             automatic tests (python -m pytest)
requirements.txt   Python libraries to install
.env.example       list of secret settings needed (no real values)
.env               your real secrets (never committed)
```
