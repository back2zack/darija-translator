# Darija ⇄ Deutsch Translator

A personal web app that translates between German and Moroccan Darija,
so family members who speak different languages can talk to each other.

Right now it translates typed text between German and Darija with Google Gemini.
Speech (microphone and reading aloud) comes in later steps.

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

## Run the app (every time)

```powershell
cd C:\Users\zakar\Documents\Projects\llm_projects\Darija_translator
.\.venv\Scripts\Activate.ps1
python -m uvicorn backend.main:app --reload
```

Or press **F5** in VS Code to start it with the debugger.

When you see `Uvicorn running on http://127.0.0.1:8000`, open your browser at:

- <http://localhost:8000> — the page "Darija ⇄ Deutsch"
- <http://localhost:8000/health> — should show `{"status":"ok"}`

`--reload` restarts the server automatically when you change a code file.

**To stop the server:** click in the PowerShell window and press `Ctrl + C`.

## Translate

On <http://localhost:8000>, choose the direction (🇩🇪 → 🇲🇦 or 🇲🇦 → 🇩🇪), type a
sentence and press **Übersetzen**. Darija is shown in Arabic script with the
Latin spelling (Arabizi) below. A translation usually takes about 3–5 seconds;
when Gemini is busy it can take longer.

The instructions sent to Gemini are in `backend/resources/gemini_prompt.txt`.
You can edit them without restarting the server.

## Run the tests

```powershell
python -m pytest
```

The tests use a fake translator, so they don't call Gemini and don't need a key.

## Project layout

```
backend/
  main.py          the web server (FastAPI) and its routes
  config.py        settings read from .env
  models.py        the request / result data shapes
  providers/       one module per AI provider (base.py = the interface, gemini_provider.py)
  resources/       the prompt (instructions) for Gemini
frontend/
  index.html       the web page
tests/             automatic tests (python -m pytest)
docs/
  PLAN.md          build steps and status
  reports/         one report per work session
requirements.txt   Python libraries to install
.env.example       list of secret settings needed (no real values)
.env               your real secrets (never committed)
```
