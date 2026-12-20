import hashlib
import hmac
import os
import secrets
from typing import Optional

from fastapi import Cookie, Depends, HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import database

COOKIE_NAME = "mf_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days


def _get_secret_key() -> str:
    env_key = os.getenv("SECRET_KEY")
    if env_key:
        return env_key
    data_dir = os.getenv("DATA_DIR", database.DATA_DIR)
    os.makedirs(data_dir, exist_ok=True)
    key_file = os.path.join(data_dir, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as f:
            key = f.read().strip()
            if key:
                return key
    key = secrets.token_urlsafe(48)
    with open(key_file, "w", encoding="utf-8") as f:
        f.write(key)
    try:
        os.chmod(key_file, 0o600)
    except Exception:
        pass
    return key


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_get_secret_key(), salt="mangaflow-session-v1")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256$200000${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        parts = stored_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        salt = parts[2]
        expected_hex = parts[3]
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def create_session_token(user_id: str) -> str:
    return _get_serializer().dumps({"uid": user_id})


def decode_session_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    try:
        data = _get_serializer().loads(token, max_age=SESSION_MAX_AGE)
        return data.get("uid")
    except (BadSignature, SignatureExpired):
        return None


def get_optional_user(request: Request) -> Optional[dict]:
    token = request.cookies.get(COOKIE_NAME)
    user_id = decode_session_token(token)
    if not user_id:
        return None
    return database.get_user_by_id(user_id)


def require_user(mf_session: Optional[str] = Cookie(default=None)) -> dict:
    user_id = decode_session_token(mf_session)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    user = database.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User session invalid",
        )
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return user


def is_registration_allowed() -> bool:
    db_val = database.get_setting("allow_registration")
    if db_val is not None:
        return db_val.strip().lower() in ("1", "true", "yes", "on")
    val = os.getenv("ALLOW_REGISTRATION", "true").strip().lower()
    return val in ("1", "true", "yes", "on")
