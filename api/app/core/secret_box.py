"""Encrypts stored secrets (MCP server tokens) with MONICOMM_SECRET_KEY.

PROJECT.md section 10: credentials are stored encrypted, never in git or logs, never sent to the
LLM. The key is a Fernet key in .env; without it no secret can be saved. Make one with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class SecretKeyMissing(RuntimeError):
    """MONICOMM_SECRET_KEY is empty or not a valid Fernet key."""


def _fernet() -> Fernet:
    key = get_settings().secret_key.strip()
    if not key:
        raise SecretKeyMissing("MONICOMM_SECRET_KEY is not set")
    try:
        return Fernet(key)
    except ValueError:
        raise SecretKeyMissing("MONICOMM_SECRET_KEY is not a valid key") from None


def available() -> bool:
    try:
        _fernet()
    except SecretKeyMissing:
        return False
    return True


def seal(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def unseal(sealed: str) -> str | None:
    """The secret, or None when it can't be read (key changed or missing, damaged value)."""
    if not sealed:
        return None
    try:
        return _fernet().decrypt(sealed.encode()).decode()
    except (InvalidToken, SecretKeyMissing, ValueError):
        return None
