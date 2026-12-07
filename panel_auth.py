"""Autenticación segura del panel web con PBKDF2-HMAC-SHA256 y cookies firmadas."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict

PBKDF2_ITERATIONS = 260_000
SESSION_TTL_SECONDS = 86_400  # 24 horas
COOKIE_NAME = "prexpe_panel_session"

# Rate limiting en memoria contra fuerza bruta (máx 5 intentos cada 5 min por IP)
_FAILED_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_ATTEMPTS = 5
_WINDOW_SECONDS = 300


def _get_session_secret() -> bytes:
    env_secret = os.getenv("PANEL_SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    # Fallback determinista por entorno si no se definió PANEL_SESSION_SECRET
    fallback = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("PREXPE_API_SECRET") or "local-prexpe-panel-secret"
    return hashlib.sha256(f"panel-session::{fallback}".encode("utf-8")).digest()


def hash_password(password: str) -> str:
    """Genera hash PBKDF2-HMAC-SHA256 con salt aleatorio de 16 bytes."""
    if len(password) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifica una contraseña contra su hash PBKDF2 en tiempo constante."""
    try:
        algo, iter_str, salt_hex, dk_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_session_token(username: str) -> str:
    """Crea un token firmado con HMAC-SHA256 para la cookie HttpOnly."""
    payload = {
        "u": username,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
        "nonce": secrets.token_hex(8),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str | None) -> str | None:
    """Valida firma y expiración del token; devuelve username o None."""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected_sig = hmac.new(
            _get_session_secret(), b64.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig.lower(), expected_sig.lower()):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return str(payload.get("u") or "")
    except Exception:
        return None


def check_rate_limit(ip: str) -> bool:
    """Retorna True si la IP puede intentar login; False si excedió 5 fallos en 5 min."""
    now = time.time()
    recent = [t for t in _FAILED_ATTEMPTS[ip] if now - t < _WINDOW_SECONDS]
    _FAILED_ATTEMPTS[ip] = recent
    return len(recent) < _MAX_ATTEMPTS


def record_failed_attempt(ip: str) -> None:
    _FAILED_ATTEMPTS[ip].append(time.time())


def clear_failed_attempts(ip: str) -> None:
    _FAILED_ATTEMPTS.pop(ip, None)
