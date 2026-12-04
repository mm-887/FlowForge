from fastapi import HTTPException, Request

from app.auth import (
    AuthError,
    authorized_parties_from_env,
    public_key_from_env,
    verify_session_token,
)


def get_engine(request: Request):
    """Get the SQLAlchemy engine for the current request."""
    return request.app.state.engine


def get_current_user(request: Request) -> str:
    """The signed-in user's id: the `sub` of the Clerk session token.

    401 when there is no valid "Authorization: Bearer <token>". 500 when the
    server has no CLERK_JWT_KEY: it never falls back to a default user.
    """
    public_key = public_key_from_env()
    if public_key is None:
        raise HTTPException(status_code=500, detail="Server authentication is not configured")

    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401, detail="Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )

    try:
        return verify_session_token(token, public_key, authorized_parties_from_env())
    except AuthError:
        raise HTTPException(
            status_code=401, detail="Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )


def get_runtime():
    """Get the runtime for the current request."""
    return None  # Placeholder for actual runtime retrieval logic
