"""One local login. The password is chosen in the browser and stored only as a salted hash."""
import hashlib
import hmac
import json
import os
import secrets
import time

from . import config

SESSION_DAYS = 30
_fails: list[float] = []


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def _read() -> dict | None:
    return json.loads(config.AUTH_FILE.read_text(encoding="utf-8")) if config.AUTH_FILE.exists() else None


def _write(d: dict) -> None:
    config.AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = config.AUTH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, config.AUTH_FILE)


def setup_needed() -> bool:
    return _read() is None


def setup(password: str) -> str:
    if not setup_needed():
        raise ValueError("A password already exists. Log in with it.")
    if len(password) < 8:
        raise ValueError("Use at least 8 characters.")
    salt = secrets.token_bytes(16)
    _write({"salt": salt.hex(), "hash": _hash(password, salt), "sessions": {}})
    return _new_session()


def login(password: str) -> str:
    now = time.time()
    _fails[:] = [t for t in _fails if now - t < 60]
    if len(_fails) >= 5:
        raise ValueError("Too many wrong tries. Wait a minute and try again.")
    d = _read()
    if d is None:
        raise ValueError("Create a password first.")
    if not hmac.compare_digest(d["hash"], _hash(password, bytes.fromhex(d["salt"]))):
        _fails.append(now)
        raise ValueError("That password is not right.")
    return _new_session()


def _key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_session() -> str:
    d, token, now = _read(), secrets.token_urlsafe(32), time.time()
    d["sessions"] = {k: v for k, v in d["sessions"].items() if v > now}
    d["sessions"][_key(token)] = now + SESSION_DAYS * 86400
    _write(d)
    return token


def valid(token: str | None) -> bool:
    d = _read()
    return bool(token and d and d["sessions"].get(_key(token), 0) > time.time())


def logout(token: str | None) -> None:
    d = _read()
    if token and d and d["sessions"].pop(_key(token), None):
        _write(d)
