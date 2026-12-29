"""Tests for the versioned API (/api/v1/...), the one the phone apps will use.

/api/v1/... and /api/... are the same routes: the web page uses /api/...,
apps use /api/v1/... (see "api = APIRouter()" in backend/main.py).
"""

import pytest
from fastapi.testclient import TestClient

from backend import access, main, usage
from tests.test_access import FakeConfig, FakeSynthesizer, FakeTranslator
from tests.test_accounts import FakeConfig as AccountsConfig
from tests.test_accounts import FakeKeyClient, bearer, make_token

client = TestClient(main.app)
GOOD = {"text": "Hallo", "source": "de", "target": "ary"}


@pytest.fixture(autouse=True)
def fakes():
    main.app.dependency_overrides[main.get_translator] = lambda: FakeTranslator()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FakeSynthesizer()
    main.app.dependency_overrides[access.get_usage_store] = lambda: usage.MemoryUsageStore(300, 100)
    yield
    main.app.dependency_overrides.clear()


def test_v1_routes_work():
    assert client.get("/api/v1/config").json() == {"auth": "family"}
    assert client.get("/api/v1/languages").status_code == 200
    response = client.post("/api/v1/translate", json=GOOD)
    assert response.status_code == 200
    assert response.json()["transliteration"] == "salam"
    assert client.post("/api/v1/speak", json={"text": "Hallo", "language": "de"}).status_code == 200


def test_web_page_addresses_still_work():
    assert client.post("/api/translate", json=GOOD).status_code == 200


def test_v1_needs_the_family_password_too():
    main.app.dependency_overrides[access.get_config] = lambda: FakeConfig(family_password="geheim")
    assert client.post("/api/v1/translate", json=GOOD).status_code == 401
    assert client.post("/api/v1/translate", json=GOOD, auth=("x", "geheim")).status_code == 200


def test_v1_with_accounts_needs_a_token(monkeypatch):
    from backend import auth

    monkeypatch.setattr(auth, "get_jwks_client", lambda url: FakeKeyClient())
    main.app.dependency_overrides[access.get_config] = lambda: AccountsConfig()
    assert client.post("/api/v1/translate", json=GOOD).status_code == 401
    response = client.post("/api/v1/translate", json=GOOD, headers=bearer(make_token()))
    assert response.status_code == 200


def test_the_documentation_shows_only_v1():
    paths = client.get("/openapi.json").json()["paths"]
    api_paths = sorted(p for p in paths if p.startswith("/api"))
    assert api_paths == [
        "/api/v1/config",
        "/api/v1/languages",
        "/api/v1/me",
        "/api/v1/speak",
        "/api/v1/transcribe",
        "/api/v1/translate",
    ]
