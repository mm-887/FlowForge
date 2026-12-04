"""Verifying Clerk session tokens.

The frontend signs users in with Clerk and sends the session token (a JWT) as
"Authorization: Bearer <token>". Clerk signs it with its private key; we check
the signature with the matching PUBLIC key, so no network call is needed and
the public key is not a secret.

This module has no FastAPI in it: `verify_session_token` takes a token and
returns the user id, or raises AuthError. app/deps.py turns that into a 401.

Settings (environment variables, read on every request so tests can change them):
    CLERK_JWT_KEY             the instance's "JWT public key" in PEM format
                              (Clerk Dashboard -> API keys). New lines may be
                              written as the two characters \\n.
    CLERK_AUTHORIZED_PARTIES  comma-separated origins allowed to use the API
                              (default: http://localhost:5173)
"""

import os

import jwt

DEFAULT_AUTHORIZED_PARTIES = ["http://localhost:5173"]
LEEWAY_SECONDS = 5  # tolerated clock difference between Clerk's servers and ours


class AuthError(Exception):
    """The token is missing, malformed, forged, expired or from the wrong origin."""


def public_key_from_env() -> str | None:
    """The PEM public key, or None when it is not configured."""
    raw = os.environ.get("CLERK_JWT_KEY", "").strip()
    if not raw:
        return None
    return raw.replace("\\n", "\n")  # .env files often hold the PEM on one line


def authorized_parties_from_env() -> list[str]:
    raw = os.environ.get("CLERK_AUTHORIZED_PARTIES", "")
    parties = [part.strip() for part in raw.split(",") if part.strip()]
    return parties or DEFAULT_AUTHORIZED_PARTIES


def verify_session_token(token: str, public_key: str, authorized_parties: list[str]) -> str:
    """Return the user id (the token's `sub`) if the token is valid, else raise AuthError."""
    try:
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],  # only this: never let the token pick its own algorithm
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "sub"], "verify_aud": False},
        )  # also checks the signature, `exp`, and `nbf` when present
    except (jwt.PyJWTError, ValueError) as error:
        # ValueError: the configured key is not a usable PEM. Either way: not signed in.
        raise AuthError(f"invalid token: {error}") from error

    sub = claims["sub"]
    if not isinstance(sub, str) or not sub:
        raise AuthError("token has no user id")

    # `azp` is the origin that asked Clerk for the token. When it is present it
    # must be one of ours, so a token minted for another site is refused.
    azp = claims.get("azp")
    if azp is not None and azp not in authorized_parties:
        raise AuthError("token was issued for another origin")

    return sub
