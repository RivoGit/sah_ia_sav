import uuid
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings
from app.core.threads import password_thread

_password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hash.verify(password, password_hash)


async def hash_password_async(password: str) -> str:
    return await password_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    return await password_thread(verify_password, password, password_hash)


def create_access_token(user_id: uuid.UUID, tenant_id: uuid.UUID, version: int = 0) -> tuple[str, int]:
    """Retourne le jeton et sa durée de validité en secondes."""
    settings = get_settings()
    expires_in = settings.access_token_expire_minutes * 60
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "ver": version,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    return jwt.decode(token, settings.secret_key, algorithms=[settings.jwt_algorithm])


def decode_session_token(token: str) -> dict:
    """Jeton de connexion uniquement (un lien de confirmation e-mail est refusé)."""
    payload = decode_access_token(token)
    if payload.get("purpose"):
        raise jwt.InvalidTokenError("mauvais usage")
    return payload


EMAIL_PURPOSE = "verify-email"


def create_email_token(user_id: uuid.UUID, email: str, days: int = 3) -> str:
    """Jeton du lien de confirmation d'adresse (inutilisable comme jeton de connexion)."""
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(user_id), "email": email, "purpose": EMAIL_PURPOSE, "iat": now,
               "exp": now + timedelta(days=days)}
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_email_token(token: str) -> dict:
    payload = decode_access_token(token)
    if payload.get("purpose") != EMAIL_PURPOSE:
        raise jwt.InvalidTokenError("mauvais usage")
    return payload
