"""Who is asking: players of the prediction game sign in with Supabase Auth (Google or an emailed
link) on the website, which sends the session's access token as "Authorization: Bearer ...".

The token is checked here with the Supabase project's public signing keys
(SUPABASE_URL/auth/v1/.well-known/jwks.json, cached), or with SUPABASE_JWT_SECRET for a project
that still signs with a shared secret: signature, expiry and audience "authenticated". No
password or email is stored by the API; a player is the token's user id (sub), with a display
name taken from the account (editable).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import jwt
from fastapi import Header, HTTPException

from app.settings import settings

AUDIENCE = "authenticated"
LEEWAY = 30            # seconds of clock difference allowed


@dataclass(frozen=True)
class Player:
    user_id: str
    display_name: str


_jwks: jwt.PyJWKClient | None = None
_jwks_lock = threading.Lock()


def _jwks_client() -> jwt.PyJWKClient:
    global _jwks
    with _jwks_lock:
        if _jwks is None:
            _jwks = jwt.PyJWKClient(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json", cache_keys=True,
                                    lifespan=3600)
        return _jwks


def default_name(claims: dict) -> str:
    """The name to show friends: the account's full name, else the part of the email before @."""
    meta = claims.get("user_metadata") or {}
    for key in ("full_name", "name", "user_name"):
        if isinstance(meta.get(key), str) and meta[key].strip():
            return meta[key].strip()[:40]
    email = claims.get("email") or ""
    return (email.split("@")[0] or "Player")[:40]


def decode_token(token: str) -> dict:
    """The token's claims once its signature, expiry and audience check out; ValueError otherwise."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise ValueError("not a token") from exc
    alg = header.get("alg")
    try:
        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise ValueError("tokens signed with a shared secret are not accepted here")
            key = settings.supabase_jwt_secret
        elif alg in ("ES256", "RS256"):
            if not settings.supabase_url:
                raise ValueError("sign-in is not set up (SUPABASE_URL)")
            key = _jwks_client().get_signing_key_from_jwt(token).key
        else:
            raise ValueError(f"unexpected token algorithm {alg}")
        claims = jwt.decode(token, key, algorithms=[alg], audience=AUDIENCE, leeway=LEEWAY,
                            options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise ValueError(str(exc)) from exc
    return claims


def delete_sign_in(user_id: str) -> bool:
    """Remove the player's Supabase Auth user (email, Google link) with the admin API. False when
    no SUPABASE_SERVICE_ROLE_KEY is set or Supabase refused (the game data is deleted anyway)."""
    if not (settings.supabase_url and settings.supabase_service_key):
        return False
    import requests

    key = settings.supabase_service_key
    try:
        resp = requests.delete(f"{settings.supabase_url}/auth/v1/admin/users/{user_id}",
                               headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=10)
    except requests.RequestException:
        return False
    return resp.status_code in (200, 204, 404)


def current_player(authorization: str | None = Header(default=None)) -> Player:
    """FastAPI dependency: the signed-in player, or 401."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Sign in to play")
    try:
        claims = decode_token(authorization.split(" ", 1)[1].strip())
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=f"Sign in again ({exc})") from exc
    return Player(user_id=str(claims["sub"]), display_name=default_name(claims))


def optional_player(authorization: str | None = Header(default=None)) -> Player | None:
    """The signed-in player if there is a valid token, else None (pages that work signed out)."""
    if not authorization:
        return None
    try:
        return current_player(authorization)
    except HTTPException:
        return None
