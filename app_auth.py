"""PIN + session cookies for the unified laptop app.

The PIN is stored as a PBKDF2 hash only. The raw PIN, cookies of other
browsers, and the signing secret are never printed or returned in APIs.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PIN_PATH = DATA / "app_pin.json"
SECRET_PATH = DATA / "app_secret"
COOKIE_NAME = "rs_session"
ITERATIONS = 200_000
SESSION_DAYS = 30


def _secret() -> bytes:
    DATA.mkdir(parents=True, exist_ok=True)
    if SECRET_PATH.exists():
        raw = SECRET_PATH.read_bytes()
        if len(raw) >= 32:
            return raw
    raw = secrets.token_bytes(32)
    fd = os.open(str(SECRET_PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    return raw


def pin_is_set() -> bool:
    try:
        d = json.loads(PIN_PATH.read_text(encoding="utf-8"))
        return bool(isinstance(d, dict) and d.get("hash") and d.get("salt"))
    except (OSError, ValueError):
        return False


def _valid_pin(pin: str) -> bool:
    p = str(pin or "")
    if len(p) < 4 or len(p) > 32:
        return False
    return all(ch.isprintable() and ch not in "\r\n\t" for ch in p)


def hash_pin(pin: str, salt: bytes | None = None) -> dict[str, str]:
    if not _valid_pin(pin):
        raise ValueError("PIN must be 4–32 characters.")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, ITERATIONS)
    return {"algo": "pbkdf2_sha256", "iter": str(ITERATIONS),
            "salt": salt.hex(), "hash": digest.hex()}


def set_pin(pin: str) -> None:
    rec = hash_pin(pin)
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = PIN_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    tmp.replace(PIN_PATH)
    try:
        os.chmod(PIN_PATH, 0o600)
    except OSError:
        pass


def verify_pin(pin: str) -> bool:
    if not _valid_pin(pin) or not pin_is_set():
        return False
    try:
        d = json.loads(PIN_PATH.read_text(encoding="utf-8"))
        salt = bytes.fromhex(d["salt"])
        expected = bytes.fromhex(d["hash"])
        iters = int(d.get("iter") or ITERATIONS)
    except (OSError, ValueError, KeyError):
        return False
    got = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iters)
    return hmac.compare_digest(got, expected)


def change_pin(current: str, new: str) -> None:
    if not verify_pin(current):
        raise ValueError("Current PIN is not correct.")
    set_pin(new)


def issue_session() -> str:
    exp = int(time.time()) + SESSION_DAYS * 86400
    nonce = secrets.token_hex(16)
    payload = f"{exp}.{nonce}".encode("ascii")
    sig = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{sig}"


def session_ok(token: str) -> bool:
    parts = str(token or "").split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()) or not nonce or not sig:
        return False
    payload = f"{exp}.{nonce}".encode("ascii")
    expect = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expect, sig)


def parse_cookie(header: str) -> str:
    for part in str(header or "").split(";"):
        part = part.strip()
        if part.startswith(COOKIE_NAME + "="):
            return part.split("=", 1)[1].strip()
    return ""


def cookie_header(token: str, secure: bool) -> str:
    parts = [f"{COOKIE_NAME}={token}", "Path=/", "HttpOnly", "SameSite=Lax",
             f"Max-Age={SESSION_DAYS * 86400}"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie_header(secure: bool) -> str:
    parts = [f"{COOKIE_NAME}=", "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=0"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def authorized(cookie_header_value: str, pin_required: bool) -> bool:
    if not pin_required:
        return True
    return session_ok(parse_cookie(cookie_header_value))
