"""Conectores cloud para Supabase (REST API) y Google Apps Script."""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from config import (
    GOOGLE_APPS_SCRIPT_TOKEN,
    GOOGLE_APPS_SCRIPT_URL,
    SUPABASE_SERVICE_ROLE_KEY,
    SUPABASE_URL,
)


def is_supabase_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)


def get_gas_config() -> tuple[str, str]:
    """Obtiene URL y token de Google Apps Script desde ajustes en BD o variables de entorno."""
    url = GOOGLE_APPS_SCRIPT_URL
    token = GOOGLE_APPS_SCRIPT_TOKEN
    try:
        if is_supabase_enabled():
            db_url = sb_get_setting("google_apps_script_url")
            db_tok = sb_get_setting("google_apps_script_token")
            if db_url:
                url = db_url
            if db_tok:
                token = db_tok
        else:
            from storage import get_local_setting

            db_url = get_local_setting("google_apps_script_url")
            db_tok = get_local_setting("google_apps_script_token")
            if db_url:
                url = db_url
            if db_tok:
                token = db_tok
    except Exception:
        pass
    return url.strip(), token.strip()


def is_gas_enabled() -> bool:
    url, _ = get_gas_config()
    return bool(url)


def _http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: Any = None,
    timeout: int = 15,
) -> Any:
    body = None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Error HTTP {exc.code} en {url}: {detail}") from exc


def _sb_headers(prefer: str | None = None) -> dict[str, str]:
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def sb_upsert_transactions(items: list[dict[str, Any]]) -> dict[str, int]:
    if not items:
        return {"inserted": 0, "existing": 0}
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_transactions?on_conflict=tx_hash"
    rows = [
        {
            "tx_hash": item["tx_hash"],
            "tx_date": item["tx_date"],
            "tx_datetime_raw": item.get("tx_datetime_raw", ""),
            "description": item.get("description", ""),
            "amount": round(float(item["amount"]), 2),
            "currency": str(item.get("currency", "PEN")).upper(),
            "direction": str(item.get("direction", "IN")).upper(),
            "raw_text": item.get("raw_text", ""),
            "source": item.get("source", "dom"),
        }
        for item in items
    ]
    res = _http_json(
        url,
        method="POST",
        headers=_sb_headers("resolution=ignore-duplicates,return=representation"),
        payload=rows,
    )
    inserted = len(res) if isinstance(res, list) else 0
    return {"inserted": inserted, "existing": max(0, len(rows) - inserted)}


def sb_list_transactions(
    limit: int = 100,
    direction: str | None = None,
    only_unclaimed: bool = False,
) -> list[dict[str, Any]]:
    params: list[tuple[str, str]] = [
        ("select", "*"),
        ("order", "tx_date.desc,id.desc"),
        ("limit", str(limit)),
    ]
    if direction:
        params.append(("direction", f"eq.{direction.upper()}"))
    if only_unclaimed:
        params.append(("verified_for_order", "is.null"))
    query = urllib.parse.urlencode(params)
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_transactions?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return res if isinstance(res, list) else []


def sb_find_matching_transaction(
    expected_amount: float,
    currency: str = "PEN",
    date_from: str | None = None,
    date_to: str | None = None,
    reference_text: str | None = None,
    tolerance: float = 0.01,
    allow_reused: bool = False,
) -> dict[str, Any] | None:
    min_amt = round(expected_amount - tolerance, 2)
    max_amt = round(expected_amount + tolerance, 2)
    params: list[tuple[str, str]] = [
        ("select", "*"),
        ("direction", "eq.IN"),
        ("currency", f"eq.{currency.upper()}"),
        ("amount", f"gte.{min_amt}"),
        ("amount", f"lte.{max_amt}"),
        ("order", "tx_date.desc,id.desc"),
        ("limit", "10"),
    ]
    if not allow_reused:
        params.append(("verified_for_order", "is.null"))
    if date_from:
        params.append(("tx_date", f"gte.{date_from}"))
    if date_to:
        params.append(("tx_date", f"lte.{date_to}"))

    query = urllib.parse.urlencode(params)
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_transactions?{query}"
    rows = _http_json(url, method="GET", headers=_sb_headers()) or []
    if reference_text:
        needle = reference_text.strip().lower()
        for row in rows:
            blob = f"{row.get('description', '')} {row.get('raw_text', '')}".lower()
            if needle in blob:
                return row
        return None
    return rows[0] if rows else None


def sb_mark_transaction_verified(tx_hash: str, order_id: str) -> None:
    query = urllib.parse.urlencode({"tx_hash": f"eq.{tx_hash}"})
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_transactions?{query}"
    _http_json(
        url,
        method="PATCH",
        headers=_sb_headers("return=minimal"),
        payload={"verified_for_order": order_id},
    )


def sb_log_verification(data: dict[str, Any]) -> dict[str, Any]:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_verifications"
    res = _http_json(
        url,
        method="POST",
        headers=_sb_headers("return=representation"),
        payload=data,
    )
    return res[0] if isinstance(res, list) and res else data


def sb_list_verifications(limit: int = 50) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode(
        [("select", "*"), ("order", "id.desc"), ("limit", str(limit))]
    )
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_verifications?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return res if isinstance(res, list) else []


def sb_create_order(order: dict[str, Any]) -> dict[str, Any]:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_orders"
    res = _http_json(
        url,
        method="POST",
        headers=_sb_headers("return=representation"),
        payload=order,
    )
    return res[0] if isinstance(res, list) and res else order


def sb_get_order(order_id: str) -> dict[str, Any] | None:
    query = urllib.parse.urlencode([("select", "*"), ("order_id", f"eq.{order_id}"), ("limit", "1")])
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_orders?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return res[0] if isinstance(res, list) and res else None


def sb_update_order(order_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    query = urllib.parse.urlencode({"order_id": f"eq.{order_id}"})
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_orders?{query}"
    res = _http_json(
        url,
        method="PATCH",
        headers=_sb_headers("return=representation"),
        payload=fields,
    )
    return res[0] if isinstance(res, list) and res else None


def sb_list_orders(limit: int = 50) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode([("select", "*"), ("order", "id.desc"), ("limit", str(limit))])
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_orders?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return res if isinstance(res, list) else []


def sb_get_panel_user(username: str) -> dict[str, Any] | None:
    query = urllib.parse.urlencode([("select", "*"), ("username", f"eq.{username}"), ("limit", "1")])
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_panel_users?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return res[0] if isinstance(res, list) and res else None


def sb_has_any_panel_user() -> bool:
    query = urllib.parse.urlencode([("select", "id"), ("limit", "1")])
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_panel_users?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    return bool(isinstance(res, list) and len(res) > 0)


def sb_upsert_panel_user(username: str, password_hash: str) -> None:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_panel_users?on_conflict=username"
    _http_json(
        url,
        method="POST",
        headers=_sb_headers("resolution=merge-duplicates,return=minimal"),
        payload={"username": username, "password_hash": password_hash},
    )


def sb_get_setting(key: str) -> str:
    query = urllib.parse.urlencode([("select", "value"), ("key", f"eq.{key}"), ("limit", "1")])
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_settings?{query}"
    res = _http_json(url, method="GET", headers=_sb_headers())
    if isinstance(res, list) and res:
        return str(res[0].get("value") or "")
    return ""


def sb_set_setting(key: str, value: str) -> None:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_settings?on_conflict=key"
    _http_json(
        url,
        method="POST",
        headers=_sb_headers("resolution=merge-duplicates,return=minimal"),
        payload={"key": key, "value": value},
    )


def sb_keepalive_ping() -> bool:
    """Ejecuta una consulta mínima en Supabase para evitar pausa por inactividad (7 días)."""
    if not is_supabase_enabled():
        return False
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/bot_verif_settings?select=key&limit=1"
    _http_json(url, method="GET", headers=_sb_headers(), timeout=10)
    return True


def fetch_prexpe_via_http(
    movements_url: str,
    cookie_header: str,
    bearer_token: str = "",
    method: str = "GET",
    request_body: str = "",
) -> dict[str, Any]:
    """Prueba y extrae movimientos de Prexpe vía HTTP directo (GET o POST) usando Cookie / Bearer Token."""
    import re
    from html import unescape
    from browser_session import (
        _extract_from_json_payload,
        parse_amount_and_direction,
        parse_date_from_text,
    )

    http_method = method.strip().upper()
    if http_method not in ("GET", "POST"):
        http_method = "GET"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/html, */*",
        "Origin": "https://app.prexpe.com.pe",
        "Referer": "https://app.prexpe.com.pe/",
    }
    if cookie_header.strip():
        headers["Cookie"] = cookie_header.strip()
    if bearer_token.strip():
        tok = bearer_token.strip()
        headers["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"

    body_bytes: bytes | None = None
    if http_method == "POST":
        raw_body = request_body.strip()
        if raw_body:
            body_bytes = raw_body.encode("utf-8")
            headers["Content-Type"] = (
                "application/json" if raw_body.startswith(("{", "[")) else "application/x-www-form-urlencoded"
            )
        else:
            body_bytes = b"{}"
            headers["Content-Type"] = "application/json"

    req = urllib.request.Request(
        movements_url.strip(), data=body_bytes, headers=headers, method=http_method
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status_code = resp.status
            final_url = resp.geturl()
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "status_code": exc.code,
            "final_url": movements_url,
            "items": [],
            "message": f"Prexpe devolvió HTTP {exc.code} (posible bloqueo WAF/sesión expirada).",
        }
    except Exception as exc:
        return {
            "ok": False,
            "status_code": 0,
            "final_url": movements_url,
            "items": [],
            "message": f"Error de conexión hacia Prexpe: {exc}",
        }

    items: list[dict[str, Any]] = []
    if "application/json" in ctype.lower() or raw.lstrip().startswith(("{", "[")):
        try:
            items = _extract_from_json_payload(json.loads(raw))
        except Exception:
            items = []

    if not items:
        # Extraer filas de tabla HTML <tr>...</tr>
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", raw, flags=re.IGNORECASE | re.DOTALL)
        for row_html in rows:
            clean_text = re.sub(r"<[^>]+>", " ", row_html)
            clean_text = re.sub(r"\s+", " ", unescape(clean_text)).strip()
            if len(clean_text) < 6:
                continue
            amt_info = parse_amount_and_direction(clean_text)
            if not amt_info:
                continue
            amount, currency, direction = amt_info
            tx_date, raw_date = parse_date_from_text(clean_text)
            items.append(
                {
                    "tx_date": tx_date,
                    "tx_datetime_raw": raw_date,
                    "description": clean_text[:180],
                    "amount": amount,
                    "currency": currency,
                    "direction": direction,
                    "raw_text": clean_text[:400],
                    "source": "http_cookie",
                }
            )

    is_login = 'name="user"' in raw or 'name="pass"' in raw or "/ingreso" in final_url.lower()
    if is_login and not items:
        return {
            "ok": False,
            "status_code": status_code,
            "final_url": final_url,
            "items": [],
            "message": "Prexpe redirigió al login (la cookie/token no fue aceptada desde esta IP o expiró).",
        }

    return {
        "ok": True,
        "status_code": status_code,
        "final_url": final_url,
        "items": items,
        "message": f"Conexión HTTP exitosa ({status_code}). Movimientos detectados: {len(items)}.",
    }


def push_to_google_apps_script(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Envía transacciones extraídas al Web App de Google Apps Script."""
    url, token = get_gas_config()
    if not url or not items:
        return None
    payload = {
        "action": "upsert_transactions",
        "token": token,
        "items": items,
    }
    return _http_json(url, method="POST", payload=payload, timeout=20)


def notify_gas_event(action: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """Envía eventos de pedidos (create_order / order_status) a Google Apps Script."""
    url, token = get_gas_config()
    if not url:
        return None
    payload = {"action": action, "token": token, **data}
    return _http_json(url, method="POST", payload=payload, timeout=20)


def test_gas_connection(url: str, token: str) -> dict[str, Any]:
    """Prueba la conexión contra el Web App de Google Apps Script."""
    payload = {"action": "upsert_transactions", "token": token, "items": []}
    return _http_json(url, method="POST", payload=payload, timeout=15) or {"ok": True}


def send_webhook_notification(callback_url: str, payload: dict[str, Any]) -> bool:
    """Notifica a la web del embudo si el pago fue ACCEPTED o REJECTED."""
    if not callback_url or not callback_url.startswith(("http://", "https://")):
        return False
    try:
        _http_json(callback_url, method="POST", payload=payload, timeout=10)
        return True
    except Exception:
        return False
