"""Autenticación estilo Binance API (API Key + API Secret con firma HMAC-SHA256)."""

import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from config import DATA_DIR, IS_VERCEL
from security import load_encrypted_note, save_encrypted_note

CREDS_FILE = DATA_DIR / "api_credentials.dpapi"
MAX_TIMESTAMP_DRIFT_SECONDS = 300


def get_active_credentials() -> dict[str, str] | None:
    """Obtiene el par (api_key, api_secret) desde variables de entorno o DPAPI local."""
    env_key = os.getenv("PREXPE_API_KEY", "").strip()
    env_secret = os.getenv("PREXPE_API_SECRET", "").strip()
    if env_key and env_secret:
        return {"api_key": env_key, "api_secret": env_secret, "source": "env"}

    if not IS_VERCEL and CREDS_FILE.exists():
        try:
            raw = load_encrypted_note(CREDS_FILE)
            data = json.loads(raw)
            if data.get("api_key") and data.get("api_secret"):
                return {
                    "api_key": data["api_key"],
                    "api_secret": data["api_secret"],
                    "source": "dpapi",
                }
        except Exception:
            return None
    return None


def generate_api_credentials() -> dict[str, str]:
    """Genera un nuevo par API Key + API Secret y lo guarda cifrado con Windows DPAPI."""
    api_key = f"pk_prexpe_{secrets.token_hex(12)}"
    api_secret = f"sk_prexpe_{secrets.token_hex(24)}"
    if not IS_VERCEL:
        save_encrypted_note(
            CREDS_FILE,
            json.dumps({"api_key": api_key, "api_secret": api_secret}),
        )
    return {"api_key": api_key, "api_secret": api_secret}


def revoke_api_credentials() -> bool:
    """Elimina las credenciales locales almacenadas."""
    if not IS_VERCEL and CREDS_FILE.exists():
        CREDS_FILE.unlink()
        return True
    return False


def mask_api_key(api_key: str) -> str:
    if len(api_key) <= 14:
        return "****"
    return f"{api_key[:12]}...{api_key[-4:]}"


def compute_hmac_signature(
    api_secret: str,
    timestamp: str,
    method: str,
    path: str,
    body_text: str = "",
) -> str:
    """Calcula firma HMAC-SHA256 estilo Binance: timestamp + METHOD + path + body."""
    payload = f"{timestamp}{method.upper()}{path}{body_text}".encode("utf-8")
    return hmac.new(api_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_binance_auth(
    creds: dict[str, str],
    header_key: str | None,
    header_timestamp: str | None,
    header_signature: str | None,
    header_secret: str | None,
    method: str,
    path: str,
    body_text: str,
) -> tuple[bool, str]:
    """Valida credenciales mediante HMAC-SHA256 (preferido) o par Key+Secret directo."""
    if not header_key or not hmac.compare_digest(header_key.strip(), creds["api_key"]):
        return False, "X-API-KEY inválida o faltante."

    # Modo 1 (Recomendado estilo Binance): X-TIMESTAMP + X-SIGNATURE (HMAC-SHA256)
    if header_signature:
        if not header_timestamp:
            return False, "Falta el header X-TIMESTAMP."
        try:
            ts_val = int(header_timestamp)
            if ts_val > 10_000_000_000:  # milisegundos -> segundos
                ts_val = ts_val // 1000
        except ValueError:
            return False, "X-TIMESTAMP inválido."

        if abs(int(time.time()) - ts_val) > MAX_TIMESTAMP_DRIFT_SECONDS:
            return False, "X-TIMESTAMP expirado (diferencia mayor a 5 minutos)."

        expected_sig = compute_hmac_signature(
            creds["api_secret"], header_timestamp, method, path, body_text
        )
        if not hmac.compare_digest(header_signature.strip().lower(), expected_sig.lower()):
            return False, "Firma X-SIGNATURE HMAC-SHA256 inválida."
        return True, "OK"

    # Modo 2 (Simple): X-API-SECRET directo
    if header_secret and hmac.compare_digest(header_secret.strip(), creds["api_secret"]):
        return True, "OK"

    return False, "Falta X-SIGNATURE (HMAC-SHA256) + X-TIMESTAMP o X-API-SECRET."
