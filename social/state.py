"""Encrypted state for the X sign-in, kept on the social-data branch.

X refresh tokens change on every use, so they can't live in a fixed GitHub secret.
They are stored encrypted (Fernet) with a key derived from X_CLIENT_SECRET, which only
GitHub Actions knows.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

FILE = "x_state.enc"


def _fernet(secret: str) -> Fernet:
    key = hashlib.sha256(("hush-social-state:" + secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def load(data_dir: Path, secret: str) -> dict:
    path = Path(data_dir) / FILE
    if not path.exists():
        return {}
    try:
        return json.loads(_fernet(secret).decrypt(path.read_bytes()))
    except InvalidToken:
        return {}


def save(data_dir: Path, secret: str, data: dict) -> None:
    (Path(data_dir) / FILE).write_bytes(_fernet(secret).encrypt(json.dumps(data).encode()))
