# Darija ⇄ Deutsch Translator

A personal web app that translates between German and Moroccan Darija,
so family members who speak different languages can talk to each other.

Right now (step 0) it is only a skeleton: a small web server that shows a
placeholder page. Translation features come in later steps (see `docs/PLAN.md`).

## What you need

- **Python 3.11 or newer** — check with `python --version`
- **Git** — check with `git --version`
- (optional) **VS Code** as editor

All commands below are for **PowerShell** on Windows.

## First-time setup (do this once)

1. Open PowerShell and go to the project folder:

   ```powershell
   cd C:\Users\zakar\Documents\Projects\llm_projects\Darija_translator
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
   pip install -r requirements.txt
   ```

5. Create your secrets file by copying the example:

   ```powershell
   Copy-Item .env.example .env
   ```

   Later you will put your API key into `.env` (open it in VS Code or Notepad).
   **Never** share or commit this file. It is not needed yet for step 0.

## Run the app (every time)

```powershell
cd C:\Users\zakar\Documents\Projects\llm_projects\Darija_translator
.\.venv\Scripts\Activate.ps1
uvicorn backend.main:app --reload
```

When you see `Uvicorn running on http://127.0.0.1:8000`, open your browser at:

- <http://localhost:8000> — the page "Darija ⇄ Deutsch"
- <http://localhost:8000/health> — should show `{"status":"ok"}`

`--reload` restarts the server automatically when you change a code file.

**To stop the server:** click in the PowerShell window and press `Ctrl + C`.

## Project layout

```
backend/
  main.py          the web server (FastAPI) and its routes
  providers/       AI providers (speech-to-text, translation, text-to-speech) — coming soon
frontend/
  index.html       the web page
docs/
  PLAN.md          build steps and status
  reports/         one report per work session
requirements.txt   Python libraries to install
.env.example       list of secret settings needed (no real values)
.env               your real secrets (never committed)
```
