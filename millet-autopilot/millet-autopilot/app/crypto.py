"""Encrypts OAuth tokens before they touch the database."""
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import config

_fernet = None


def _key() -> bytes:
    if config.TOKEN_ENC_KEY:
        return config.TOKEN_ENC_KEY.encode()
    # Dev convenience only: generate a local key file. In production set TOKEN_ENC_KEY.
    p = Path(config.BASE_DIR) / ".secrets" / "token.key"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(Fernet.generate_key())
        os.chmod(p, 0o600)
    return p.read_bytes()


def _f() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_key())
    return _fernet


def encrypt(plain: str) -> str:
    return _f().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _f().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("Stored token cannot be decrypted (TOKEN_ENC_KEY changed?)") from e
