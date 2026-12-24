"""Encrypt tokens at rest with a key derived from SESSION_SECRET."""

import base64
import hashlib

from cryptography.fernet import Fernet

from .config import settings


def _f():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("bidwise-tokens:" + settings.session_secret).encode()).digest()))


def encrypt(s: str) -> str:
    return _f().encrypt(s.encode()).decode()


def decrypt(s: str) -> str:
    return _f().decrypt(s.encode()).decode()
