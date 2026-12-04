"""Tests for real authentication (app/auth.py and get_current_user in app/deps.py).

Run from the repo root:  python -m pytest tests -v
Needs:  PyJWT[crypto] (in requirements.txt)

WHY: every endpoint trusts get_current_user to say WHO is asking, and every
ownership check (a workflow, run or step that belongs to someone else is a 404)
rests on it. If a forged, expired or foreign token is ever accepted, one user
can read another's workflows. So each way a token can be wrong gets a test.

No network and no Clerk: the tests make their own RSA key pair, sign tokens
with the private half, and give the app the public half through CLERK_JWT_KEY,
exactly as Clerk's real public key is given in production.

CONTRACT
    verify_session_token(token, public_key, authorized_parties) -> str
        returns the `sub` claim; raises AuthError for anything wrong:
        bad or missing signature, an algorithm other than RS256, no `exp` or
        `sub`, expired (5 s of clock leeway), not yet valid (`nbf`), or an `azp`
        that is not an authorized party. A missing `azp` is fine.
    get_current_user (FastAPI dependency)
        no CLERK_JWT_KEY                 -> 500 (never a default user)
        no / non-Bearer / invalid token  -> 401, "WWW-Authenticate: Bearer"
        valid token                      -> the `sub` string
"""

import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.auth import (
    AuthError,
    authorized_parties_from_env,
    public_key_from_env,
    verify_session_token,
)
from app.db import create_tables
from app.deps import get_engine
from app.main import app

ORIGIN = "http://localhost:5173"


# --- keys and tokens ---------------------------------------------------------

def make_key_pair() -> tuple[str, str]:
    """(private PEM, public PEM)"""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    return private, public


PRIVATE, PUBLIC = make_key_pair()        # "Clerk's" key pair
OTHER_PRIVATE, OTHER_PUBLIC = make_key_pair()  # an attacker's key pair


def claims(**overrides) -> dict:
    now = int(time.time())
    base = {"sub": "user_alice", "iat": now, "nbf": now - 10, "exp": now + 60, "azp": ORIGIN}
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}  # None removes a claim


def token(private=PRIVATE, **overrides) -> str:
    return jwt.encode(claims(**overrides), private, algorithm="RS256")


def verify(t: str, parties=None) -> str:
    return verify_session_token(t, PUBLIC, parties if parties is not None else [ORIGIN])


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# --- verify_session_token: the good path --------------------------------------

def test_a_valid_token_returns_the_sub():
    assert verify(token()) == "user_alice"


def test_a_token_without_azp_is_accepted():
    assert verify(token(azp=None)) == "user_alice"


def test_azp_may_be_any_of_several_authorized_parties():
    t = token(azp="https://app.example.com")
    assert verify(t, [ORIGIN, "https://app.example.com"]) == "user_alice"


def test_a_token_that_expired_a_moment_ago_is_tolerated_for_clock_skew():
    assert verify(token(exp=int(time.time()) - 2)) == "user_alice"


# --- verify_session_token: every way to be refused ----------------------------

def test_an_expired_token_is_refused():
    with pytest.raises(AuthError):
        verify(token(exp=int(time.time()) - 3600))


def test_a_token_that_is_not_valid_yet_is_refused():
    with pytest.raises(AuthError):
        verify(token(nbf=int(time.time()) + 3600))


def test_a_token_signed_with_another_key_is_refused():
    with pytest.raises(AuthError):
        verify(token(private=OTHER_PRIVATE))


def test_a_tampered_payload_is_refused():
    header, _payload, signature = token().split(".")
    forged_payload = b64(json.dumps(claims(sub="user_admin")).encode())
    with pytest.raises(AuthError):
        verify(f"{header}.{forged_payload}.{signature}")


def test_an_unsigned_alg_none_token_is_refused():
    header = b64(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    payload = b64(json.dumps(claims()).encode())
    with pytest.raises(AuthError):
        verify(f"{header}.{payload}.")


def test_the_hs256_trick_with_the_public_key_as_secret_is_refused():
    # Classic attack: sign with HMAC using the PUBLIC key (which everyone knows)
    # and hope the server treats it as a shared secret. Only RS256 is allowed.
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(json.dumps(claims()).encode())
    signature = hmac.new(PUBLIC.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    with pytest.raises(AuthError):
        verify(f"{header}.{payload}.{b64(signature)}")


def test_a_token_without_exp_is_refused():
    with pytest.raises(AuthError):
        verify(token(exp=None))


def test_a_token_without_sub_is_refused():
    with pytest.raises(AuthError):
        verify(token(sub=None))


def test_an_empty_sub_is_refused():
    with pytest.raises(AuthError):
        verify(token(sub=""))


def test_a_token_for_another_origin_is_refused():
    with pytest.raises(AuthError):
        verify(token(azp="https://evil.example.com"))


def test_garbage_is_refused():
    for junk in ["", "not-a-jwt", "a.b.c", "....", "Bearer abc"]:
        with pytest.raises(AuthError):
            verify(junk)


def test_an_unusable_public_key_refuses_everything():
    with pytest.raises(AuthError):
        verify_session_token(token(), "this is not a PEM key", [ORIGIN])


# --- settings read from the environment ---------------------------------------

def test_the_public_key_is_none_when_not_configured(monkeypatch):
    monkeypatch.delenv("CLERK_JWT_KEY", raising=False)
    assert public_key_from_env() is None
    monkeypatch.setenv("CLERK_JWT_KEY", "   ")
    assert public_key_from_env() is None


def test_escaped_newlines_in_the_key_become_real_ones(monkeypatch):
    monkeypatch.setenv("CLERK_JWT_KEY", PUBLIC.strip().replace("\n", "\\n"))
    assert public_key_from_env() == PUBLIC.strip()
    assert verify_session_token(token(), public_key_from_env(), [ORIGIN]) == "user_alice"


def test_authorized_parties_default_to_the_vite_dev_origin(monkeypatch):
    monkeypatch.delenv("CLERK_AUTHORIZED_PARTIES", raising=False)
    assert authorized_parties_from_env() == [ORIGIN]


def test_authorized_parties_are_split_on_commas_and_trimmed(monkeypatch):
    monkeypatch.setenv("CLERK_AUTHORIZED_PARTIES", " https://a.example , https://b.example ,, ")
    assert authorized_parties_from_env() == ["https://a.example", "https://b.example"]


# --- get_current_user through the real app -------------------------------------
# NO dependency override for the user here: this is the real thing.

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLERK_JWT_KEY", PUBLIC)
    monkeypatch.delenv("CLERK_AUTHORIZED_PARTIES", raising=False)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine)
    app.dependency_overrides[get_engine] = lambda: engine
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def bearer(sub="user_alice", **overrides) -> dict:
    return {"Authorization": f"Bearer {token(sub=sub, **overrides)}"}


GRAPH = {"version": 1, "name": "Mine", "nodes": [], "edges": []}


def test_no_authorization_header_is_401(client):
    response = client.get("/api/workflows")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "Not signed in"}


def test_a_non_bearer_scheme_is_401(client):
    assert client.get("/api/workflows", headers={"Authorization": "Basic abc"}).status_code == 401


def test_bearer_with_no_token_is_401(client):
    assert client.get("/api/workflows", headers={"Authorization": "Bearer "}).status_code == 401


def test_a_forged_token_is_401(client):
    forged = {"Authorization": f"Bearer {token(private=OTHER_PRIVATE)}"}
    assert client.get("/api/workflows", headers=forged).status_code == 401


def test_an_expired_token_is_401(client):
    response = client.get("/api/workflows", headers=bearer(exp=int(time.time()) - 3600))
    assert response.status_code == 401


def test_a_valid_token_is_accepted(client):
    assert client.get("/api/workflows", headers=bearer()).status_code == 200


def test_the_scheme_name_is_case_insensitive(client):
    headers = {"Authorization": f"bearer {token()}"}
    assert client.get("/api/workflows", headers=headers).status_code == 200


def test_every_route_needs_a_token(client):
    for method, path in [
        ("get", "/api/workflows"),
        ("post", "/api/workflows"),
        ("get", "/api/workflows/1"),
        ("put", "/api/workflows/1"),
        ("post", "/api/workflows/1/run"),
        ("get", "/api/runs"),
        ("get", "/api/runs/1"),
    ]:
        assert getattr(client, method)(path).status_code == 401, f"{method} {path}"


def test_the_server_refuses_to_run_without_a_configured_key(client, monkeypatch):
    monkeypatch.delenv("CLERK_JWT_KEY")
    response = client.get("/api/workflows", headers=bearer())
    assert response.status_code == 500          # a loud misconfiguration,
    assert response.status_code != 200          # never an open door


def test_workflows_are_stored_under_the_token_sub(client):
    created = client.post("/api/workflows", json=GRAPH, headers=bearer("user_alice"))
    assert created.status_code == 201
    mine = client.get("/api/workflows", headers=bearer("user_alice")).json()
    assert [w["id"] for w in mine] == [created.json()["id"]]


def test_one_user_cannot_see_another_users_workflow(client):
    wf = client.post("/api/workflows", json=GRAPH, headers=bearer("user_alice")).json()["id"]
    bob = bearer("user_bob")
    assert client.get("/api/workflows", headers=bob).json() == []
    assert client.get(f"/api/workflows/{wf}", headers=bob).status_code == 404
    assert client.put(f"/api/workflows/{wf}", json=GRAPH, headers=bob).status_code == 404
    assert client.post(f"/api/workflows/{wf}/run", headers=bob).status_code == 404


def test_one_user_cannot_see_another_users_runs(client):
    alice = bearer("user_alice")
    wf = client.post("/api/workflows", json=GRAPH, headers=alice).json()["id"]
    # An empty graph is invalid, so no run starts; the history stays empty for both.
    assert client.post(f"/api/workflows/{wf}/run", headers=alice).status_code == 422
    assert client.get("/api/runs", headers=bearer("user_bob")).json()["items"] == []
    assert client.get("/api/runs/1", headers=bearer("user_bob")).status_code == 404
