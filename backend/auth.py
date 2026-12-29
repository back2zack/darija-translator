"""User accounts: check the login token that Supabase Auth gives each user.

How it works:
1. The page signs the user in with Supabase Auth (email + password). Supabase
   answers with an "access token": a JWT, a small signed text that says
   "this is user <id>", valid for about an hour (the page renews it by itself).
2. The page sends it with every API call: "Authorization: Bearer <token>".
3. We check Supabase's signature with Supabase's PUBLIC keys (the JWKS address
   below). No secret is needed: only Supabase has the private key that signs,
   and anyone can check with the public one. A changed or expired token fails.

Phone apps (later) use the very same tokens, so the API is ready for them.
"""

from dataclasses import dataclass
from functools import lru_cache

import jwt

# Supabase signs with ES256 (newer projects) or RS256; never accept "none" or HS256
# here (HS256 would need the shared secret, which we don't use).
ALGORITHMS = ["ES256", "RS256"]


@dataclass(frozen=True)
class User:
    id: str  # Supabase's user id (a UUID); stored as user_id in usage_events
    email: str | None


class InvalidLogin(Exception):
    """The token is missing, broken, expired or not from our Supabase project."""


def issuer(supabase_url: str) -> str:
    return supabase_url.rstrip("/") + "/auth/v1"


@lru_cache
def get_jwks_client(supabase_url: str) -> jwt.PyJWKClient:
    """Fetches Supabase's public keys once and keeps them (asks again for a new key id)."""
    return jwt.PyJWKClient(issuer(supabase_url) + "/.well-known/jwks.json", cache_keys=True)


def verify_token(token: str, supabase_url: str) -> User:
    """Return the user the token belongs to, or raise InvalidLogin."""
    try:
        key = get_jwks_client(supabase_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience="authenticated",  # a signed-in user (not an anonymous key)
            issuer=issuer(supabase_url),  # made by OUR Supabase project
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as error:
        raise InvalidLogin(type(error).__name__) from error
    # Supabase's "anonymous sign-ins" (off in our project) also give "authenticated"
    # tokens. Refuse them anyway, so switching that on by mistake can't open the app.
    if claims.get("is_anonymous"):
        raise InvalidLogin("anonymous user")
    return User(id=claims["sub"], email=claims.get("email"))
