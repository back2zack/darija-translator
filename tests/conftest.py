"""Loaded by pytest before any test file.

The tests must not depend on your private .env: with FAMILY_PASSWORD set there, every
request in the tests would get 401. Setting the values here first wins, because
load_dotenv() never overwrites a variable that already exists.
The password tests (test_access.py) use their own fake settings.
"""

import os

os.environ["FAMILY_PASSWORD"] = ""  # no password in the tests
# Never touch the real (Supabase) database: without DATABASE_URL the app counts in
# memory. The database tests (test_db.py, test_usage.py) use a temporary SQLite one.
os.environ["DATABASE_URL"] = ""
# Family-password mode unless a test asks for accounts (test_accounts.py).
os.environ["SUPABASE_URL"] = ""
os.environ["DAILY_REQUEST_LIMIT"] = "100000"  # the tests make many requests
os.environ["DAILY_SPEAK_LIMIT"] = "100000"
