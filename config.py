"""Configuración central del Verificador de Pagos Prexpe."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.getenv("PREXPE_DATA_DIR", str(BASE_DIR / "data")))
PROFILE_DIR = Path(os.getenv("PREXPE_PROFILE_DIR", str(BASE_DIR / "browser_profile")))
DB_PATH = DATA_DIR / "prexpe_pagos.db"
SELECTORS_OVERRIDE_PATH = DATA_DIR / "selectors.json"

PREXPE_HOME_URL = "https://www.prexpe.com.pe/"
PREXPE_APP_URL = "https://app.prexpe.com.pe/"

KEEP_ALIVE_INTERVAL_SECONDS = 45
AUTO_SYNC_INTERVAL_SECONDS = 60
DEFAULT_AMOUNT_TOLERANCE = 0.01

PORT = int(os.getenv("PORT", "8765"))
HOST = os.getenv("HOST", "0.0.0.0" if os.getenv("PORT") else "127.0.0.1")

IS_VERCEL = bool(os.getenv("VERCEL"))
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
GOOGLE_APPS_SCRIPT_URL = os.getenv("GOOGLE_APPS_SCRIPT_URL", "")
GOOGLE_APPS_SCRIPT_TOKEN = os.getenv("GOOGLE_APPS_SCRIPT_TOKEN", "")
API_SECRET_KEY = os.getenv("API_SECRET_KEY", "")


def ensure_directories() -> None:
    """Crea los directorios necesarios para datos y perfil persistente."""
    if IS_VERCEL:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
