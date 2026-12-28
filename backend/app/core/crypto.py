"""Chiffrement des secrets stockés en base (clés API des boutiques)."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class SecretError(RuntimeError):
    pass


@lru_cache
def _fernet() -> Fernet:
    key = get_settings().encryption_key
    if not key:
        raise SecretError("ENCRYPTION_KEY manquante dans le fichier .env")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise SecretError("ENCRYPTION_KEY invalide (clé Fernet attendue)") from exc


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecretError("Secret illisible : ENCRYPTION_KEY a changé ?") from exc


def secret_hint(value: str) -> str:
    """Les 4 derniers caractères, pour reconnaître une clé sans l'afficher."""
    return "…" + value[-4:] if len(value) >= 8 else "…"
