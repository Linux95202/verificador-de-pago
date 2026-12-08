"""Parser de notificaciones push de Prexpe enviadas por la app Android."""

import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

LIMA_TZ = timezone(timedelta(hours=-5))
DEDUP_BUCKET_MS = 300_000  # 5 min: re-publicaciones de la misma notificación no duplican el pago

_AMOUNT_PREFIX = re.compile(
    r"(?P<curr>S/\.?|PEN|USD|US\$|\$)\s*(?P<num>\d[\d.,]*)", re.IGNORECASE
)
_AMOUNT_SUFFIX = re.compile(
    r"(?P<num>\d[\d.,]*)\s*(?P<curr>soles?|d[oó]lares?|usd|pen)\b", re.IGNORECASE
)

_IN_WORDS = (
    "recibiste", "has recibido", "recibido", "te enviaron", "te envió", "te envio",
    "envió un pago", "envio un pago", "te yapeó", "te yapeo", "yapeo",
    "te transfirieron", "te transfirió", "te depositaron", "abono", "depósito",
    "deposito", "ingreso", "te pagaron", "pago recibido", "transferencia recibida",
)
_OUT_WORDS = (
    "enviaste", "transferiste", "pagaste", "retiro", "compra", "débito", "debito",
    "cargo", "realizaste", "pago de", "pago a",
)


def _to_number(raw: str) -> float | None:
    s = raw.strip().rstrip(".,")
    if not s:
        return None
    if "," in s and "." in s:
        # El último separador es el decimal
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = f"{head.replace(',', '')}.{tail}" if len(tail) in (1, 2) else s.replace(",", "")
    try:
        value = round(float(s), 2)
    except ValueError:
        return None
    return value if value > 0 else None


def _currency(raw: str) -> str:
    c = raw.upper().replace(".", "")
    return "USD" if c in ("USD", "US$", "$") or c.startswith("DOLAR") or c.startswith("DÓLAR") else "PEN"


def extract_amount(text: str) -> tuple[float, str] | None:
    for pattern in (_AMOUNT_PREFIX, _AMOUNT_SUFFIX):
        match = pattern.search(text)
        if match:
            amount = _to_number(match.group("num"))
            if amount:
                return amount, _currency(match.group("curr"))
    return None


def detect_direction(text: str) -> str | None:
    lower = text.lower()
    in_pos = [lower.find(w) for w in _IN_WORDS if w in lower]
    out_pos = [lower.find(w) for w in _OUT_WORDS if w in lower]
    if in_pos and not out_pos:
        return "IN"
    if out_pos and not in_pos:
        return "OUT"
    if in_pos and out_pos:
        return "IN" if min(in_pos) <= min(out_pos) else "OUT"
    return None


def parse_notification(
    title: str,
    text: str,
    posted_ms: int | None = None,
    package: str = "",
    provider: str = "prexpe",
) -> tuple[dict[str, Any] | None, str]:
    """Devuelve (movimiento, motivo). Si no es un pago reconocible, movimiento=None."""
    title = (title or "").strip()
    text = (text or "").strip()
    full = f"{title} {text}".strip()
    if not full:
        return None, "Notificación vacía."

    amt = extract_amount(full)
    if not amt:
        return None, "No se encontró un monto (ej. S/ 10.00)."
    direction = detect_direction(full)
    if not direction:
        return None, "No se pudo saber si es ingreso o salida (faltan palabras como 'recibiste')."

    ts_ms = int(posted_ms) if posted_ms and posted_ms > 0 else int(time.time() * 1000)
    moment = datetime.fromtimestamp(ts_ms / 1000, LIMA_TZ)
    bucket = ts_ms // DEDUP_BUCKET_MS
    digest = hashlib.sha256(f"notif|{title}|{text}|{bucket}".encode("utf-8")).hexdigest()[:24]
    amount, currency = amt
    prov = (provider or "prexpe").strip().lower()
    if prov not in ("prexpe", "yape", "ligo"):
        prov = "app"
    return (
        {
            "tx_hash": digest,
            "tx_date": moment.strftime("%Y-%m-%d"),
            "tx_time": moment.strftime("%H:%M:%S"),
            "tx_datetime_raw": moment.strftime("%Y-%m-%d %H:%M:%S"),
            "description": full[:180],
            "amount": amount,
            "currency": currency,
            "direction": direction,
            "raw_text": f"[{prov}:{package}] {full}"[:400],
            "source": f"android_{prov}",
        },
        "OK",
    )
