"""Tests for user accounts (backend/auth.py and the accounts mode in access.py).

They never call Supabase: the tests make their own key pair, sign their own
tokens with it, and hand the app the matching public key.
"""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from backend import access, auth, main, usage
from tests.test_access import FakeSynthesizer, FakeTranslator

SUPABASE_URL = "https://example-project.supabase.co"
ISSUER = SUPABASE_URL + "/auth/v1"
GOOD = {"text": "Hallo", "source": "de", "target": "ary"}

private_key = ec.generate_private_key(ec.SECP256R1())
other_private_key = ec.generate_private_key(ec.SECP256R1())  # not Supabase's

client = TestClient(main.app)


class FakeConfig:
    def __init__(self, supabase_url=SUPABASE_URL):
        self.supabase_url = supabase_url
        self.supabase_publishable_key = "sb_publishable_test"
        self.family_password = "geheim"  # ignored with accounts
        self.daily_request_limit = 300
        self.daily_speak_limit = 100


class FakeKeyClient:
    """Stands in for jwt.PyJWKClient: always returns our public key."""

    def get_signing_key_from_jwt(self, token):
        return private_key.public_key()


def make_token(user_id="user-123", key=None, **changes):
    claims = {
        "sub": user_id,
        "email": "mama@example.com",
        "aud": "authenticated",
        "iss": ISSUER,
        "exp": int(time.time()) + 3600,
    }
    claims.update(changes)
    return jwt.encode(claims, key or private_key, algorithm="ES256")


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def store(monkeypatch):
    """Accounts mode with fake providers and a fresh usage count."""
    monkeypatch.setattr(auth, "get_jwks_client", lambda url: FakeKeyClient())
    store = usage.MemoryUsageStore(300, 100)
    main.app.dependency_overrides[access.get_config] = lambda: FakeConfig()
    main.app.dependency_overrides[access.get_usage_store] = lambda: store
    main.app.dependency_overrides[main.get_translator] = lambda: FakeTranslator()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FakeSynthesizer()
    yield store
    main.app.dependency_overrides.clear()


def test_config_tells_the_page_to_show_the_login(store):
    assert client.get("/api/config").json() == {
        "auth": "accounts",
        "supabase_url": SUPABASE_URL,
        "supabase_publishable_key": "sb_publishable_test",
    }


def test_config_sends_the_captcha_site_key(store):
    config = FakeConfig()
    config.turnstile_site_key = "1x00000000000000000000AA"  # Cloudflare's public test key
    main.app.dependency_overrides[access.get_config] = lambda: config
    assert client.get("/api/config").json()["captcha_site_key"] == "1x00000000000000000000AA"


def test_config_without_accounts_says_family():
    main.app.dependency_overrides[access.get_config] = lambda: FakeConfig(supabase_url="")
    try:
        assert client.get("/api/config").json() == {"auth": "family"}
    finally:
        main.app.dependency_overrides.clear()


def test_page_is_open_with_accounts(store):
    # No family password box: the page shows its own login.
    assert client.get("/").status_code == 200


def test_api_without_login_is_refused(store):
    response = client.post("/api/translate", json=GOOD)
    assert response.status_code == 401
    assert response.json()["detail"]["kind"] == "login_required"
    assert store.count_today().total == 0  # not counted


def test_family_password_is_not_enough_with_accounts(store):
    response = client.post("/api/translate", json=GOOD, auth=("mama", "geheim"))
    assert response.status_code == 401


def test_valid_login_works_and_is_counted_for_that_user(store, monkeypatch):
    seen = []
    original = store.try_use
    monkeypatch.setattr(store, "try_use", lambda kind, user_id, size=None: seen.append(user_id) or original(kind, user_id, size))
    response = client.post("/api/translate", json=GOOD, headers=bearer(make_token("user-123")))
    assert response.status_code == 200
    assert seen == ["user-123"]


@pytest.mark.parametrize(
    "token",
    [
        make_token(exp=int(time.time()) - 10),  # expired
        make_token(iss="https://someone-else.supabase.co/auth/v1"),  # other project
        make_token(aud="anon"),  # not a signed-in user
        make_token(key=other_private_key),  # signed by someone else
        make_token(is_anonymous=True),  # Supabase anonymous user
        "not-a-token",
    ],
    ids=["expired", "other-project", "not-signed-in", "wrong-signature", "anonymous", "garbage"],
)
def test_bad_tokens_are_refused(store, token):
    response = client.post("/api/translate", json=GOOD, headers=bearer(token))
    assert response.status_code == 401
    assert response.json()["detail"]["kind"] == "login_required"


def test_token_without_user_id_is_refused(store):
    claims = {"aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 60}
    token = jwt.encode(claims, private_key, algorithm="ES256")
    assert client.post("/api/translate", json=GOOD, headers=bearer(token)).status_code == 401


def test_hs256_token_is_refused(store):
    # A token "signed" with a shared secret must never be accepted.
    token = jwt.encode(
        {"sub": "x", "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 60},
        "some-secret-that-is-long-enough-for-hs256",
        algorithm="HS256",
    )
    assert client.post("/api/translate", json=GOOD, headers=bearer(token)).status_code == 401


def test_all_api_routes_need_a_login(store):
    assert client.post("/api/speak", json={"text": "Hallo", "language": "de"}).status_code == 401
    files = {"audio": ("a.wav", b"RIFF", "audio/wav")}
    assert client.post("/api/transcribe", files=files, data={"language": "de"}).status_code == 401
