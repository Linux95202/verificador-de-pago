"""API FastAPI y servidor del panel web para verificación de pagos Prexpe."""

import hashlib
import hmac
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api_auth import (
    generate_api_credentials,
    get_active_credentials,
    mask_api_key,
    revoke_api_credentials,
    verify_binance_auth,
)
from cloud_sync import (
    get_gas_config,
    is_gas_enabled,
    is_supabase_enabled,
    notify_gas_event,
    push_to_google_apps_script,
    sb_keepalive_ping,
    test_gas_connection,
)
from config import API_SECRET_KEY, BASE_DIR, DEFAULT_AMOUNT_TOLERANCE, HOST, IS_VERCEL, PORT
from notif_parser import parse_notification
from panel_auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    check_rate_limit,
    clear_failed_attempts,
    create_session_token,
    hash_password,
    record_failed_attempt,
    verify_password,
    verify_session_token,
)
from storage import (
    get_order,
    get_panel_user,
    get_setting,
    has_any_panel_user,
    init_db,
    list_orders,
    list_transactions,
    list_verifications,
    set_setting,
    upsert_panel_user,
    upsert_transactions,
)
from verifier import (
    auto_confirm_pending_orders_for_tx,
    confirm_payment_order,
    create_payment_order,
    verify_payment,
)

def _ensure_single_admin() -> None:
    """Asegura que exista únicamente el usuario admin inicial (sin registro público)."""
    try:
        if not has_any_panel_user():
            initial_pw = os.getenv("PANEL_ADMIN_PASSWORD", "admin2027")
            upsert_panel_user("admin", hash_password(initial_pw))
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_db()
        _ensure_single_admin()
    except Exception:
        pass
    yield


app = FastAPI(
    title="Verificador de Pagos Prexpe",
    version="1.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

STATIC_DIR = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def require_panel_session(request: Request) -> str:
    """Exige cookie HttpOnly firmada del panel web."""
    token = request.cookies.get(COOKIE_NAME)
    username = verify_session_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="Sesión del panel no iniciada o expirada.")
    return username


async def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_timestamp: str | None = Header(default=None),
    x_signature: str | None = Header(default=None),
    x_api_secret: str | None = Header(default=None),
) -> None:
    """Protege endpoints con credenciales estilo Binance (API Key + HMAC-SHA256) o sesión del panel."""
    if verify_session_token(request.cookies.get(COOKIE_NAME)):
        return

    if API_SECRET_KEY and x_api_key == API_SECRET_KEY:
        return

    creds = get_active_credentials()
    if creds:
        # Permitir uso directo desde el propio panel local (127.0.0.1 / localhost) si no envía X-API-KEY
        client_host = request.client.host if request.client else ""
        is_local_ui = (
            not IS_VERCEL
            and client_host in ("127.0.0.1", "::1", "localhost")
            and not x_api_key
            and not x_signature
            and not x_api_secret
        )
        if is_local_ui:
            return

        body_bytes = await request.body()
        ok, err = verify_binance_auth(
            creds=creds,
            header_key=x_api_key,
            header_timestamp=x_timestamp,
            header_signature=x_signature,
            header_secret=x_api_secret,
            method=request.method,
            path=request.url.path,
            body_text=body_bytes.decode("utf-8", errors="ignore"),
        )
        if not ok:
            raise HTTPException(status_code=401, detail=err)
        return

    if API_SECRET_KEY and x_api_key != API_SECRET_KEY:
        raise HTTPException(status_code=401, detail="X-API-Key inválida o faltante.")


class VerifyRequest(BaseModel):
    expected_amount: float = Field(..., gt=0, description="Monto esperado a verificar")
    currency: str = Field(default="PEN", description="Moneda: PEN o USD")
    order_id: str | None = Field(default=None, description="ID de pedido para marcar el pago como usado")
    date_from: str | None = Field(default=None, description="Fecha mínima YYYY-MM-DD")
    date_to: str | None = Field(default=None, description="Fecha máxima YYYY-MM-DD")
    reference_text: str | None = Field(default=None, description="Texto o nombre opcional en la descripción")
    tolerance: float = Field(default=DEFAULT_AMOUNT_TOLERANCE, ge=0)
    claim_transaction: bool = Field(default=True)
    allow_reused: bool = Field(default=False)


class CreateOrderRequest(BaseModel):
    amount: float = Field(..., gt=0, description="Monto único a cobrar")
    currency: str = Field(default="PEN", description="Moneda: PEN o USD")
    customer_name: str = Field(default="", description="Nombre o referencia del cliente")
    callback_url: str = Field(default="", description="Webhook de tu web para notificar ACCEPTED o REJECTED")
    ttl_minutes: int = Field(default=10, ge=1, le=120, description="Minutos de validez del pedido")


class PanelAuthRequest(BaseModel):
    username: str = Field(default="admin", min_length=3, max_length=40)
    password: str = Field(..., min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


class GasConfigRequest(BaseModel):
    url: str = Field(..., min_length=10, description="URL /exec de Google Apps Script")
    token: str = Field(default="", description="Token secreto configurado en Code.gs")


class PushNotificationRequest(BaseModel):
    provider: str = Field(default="prexpe", max_length=40)
    package: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=500)
    text: str = Field(default="", max_length=2000)
    posted_at_ms: int = Field(default=0, ge=0)
    dry_run: bool = Field(default=False, description="Solo probar el parser/conexión sin guardar")


@app.get("/")
@app.get("/api/index")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "mode": "vercel-serverless" if IS_VERCEL else "local",
        "supabase_enabled": is_supabase_enabled(),
        "google_script_enabled": is_gas_enabled(),
        "source": "android_app",
    }


@app.get("/api/keepalive")
async def keepalive() -> dict[str, Any]:
    """Endpoint ligero para mantener Supabase activo 24/7 sin exponer datos."""
    ping_ok = False
    if is_supabase_enabled():
        try:
            ping_ok = sb_keepalive_ping()
        except Exception:
            ping_ok = False
    return {"ok": True, "supabase_active": ping_ok}


def _set_session_cookie(response: JSONResponse, username: str) -> None:
    token = create_session_token(username)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=IS_VERCEL,
    )


@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    _ensure_single_admin()
    username = verify_session_token(request.cookies.get(COOKIE_NAME))
    return {
        "authenticated": bool(username),
        "username": username,
    }


@app.post("/api/auth/login")
async def auth_login(request: Request, payload: PanelAuthRequest) -> JSONResponse:
    _ensure_single_admin()
    ip = request.client.host if request.client else "unknown"
    if not check_rate_limit(ip):
        raise HTTPException(
            status_code=429,
            detail="Demasiados intentos fallidos. Espera 5 minutos.",
        )

    uname = payload.username.strip().lower()
    try:
        user = get_panel_user(uname)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Error conectando con la base de datos: {exc}",
        ) from exc
    if not user or not verify_password(payload.password, user["password_hash"]):
        record_failed_attempt(ip)
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos.")

    clear_failed_attempts(ip)
    res = JSONResponse({"ok": True, "username": uname})
    _set_session_cookie(res, uname)
    return res


@app.post("/api/auth/logout")
async def auth_logout() -> JSONResponse:
    res = JSONResponse({"ok": True})
    res.delete_cookie(COOKIE_NAME)
    return res


@app.post("/api/auth/change-password")
async def auth_change_password(
    payload: ChangePasswordRequest,
    username: str = Depends(require_panel_session),
) -> dict[str, Any]:
    user = get_panel_user(username)
    if not user or not verify_password(payload.current_password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="La contraseña actual es incorrecta.")
    new_hash = hash_password(payload.new_password)
    upsert_panel_user(username, new_hash)
    return {"ok": True, "message": "Contraseña actualizada correctamente."}


@app.get("/api/transactions", dependencies=[Depends(require_api_key)])
async def get_transactions(
    limit: int = 100,
    direction: str | None = None,
    only_unclaimed: bool = False,
) -> dict[str, Any]:
    items = list_transactions(limit=limit, direction=direction, only_unclaimed=only_unclaimed)
    return {"items": items, "count": len(items)}


@app.post("/api/verify", dependencies=[Depends(require_api_key)])
async def verify_endpoint(payload: VerifyRequest) -> dict[str, Any]:
    """Verifica automáticamente si un monto/fecha existe en las transacciones de Prexpe."""
    try:
        return verify_payment(
            expected_amount=payload.expected_amount,
            currency=payload.currency,
            order_id=payload.order_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            reference_text=payload.reference_text,
            tolerance=payload.tolerance,
            claim_transaction=payload.claim_transaction,
            allow_reused=payload.allow_reused,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/verifications", dependencies=[Depends(require_api_key)])
async def get_verifications(limit: int = 50) -> dict[str, Any]:
    items = list_verifications(limit=limit)
    return {"items": items, "count": len(items)}


@app.post("/api/orders/create", dependencies=[Depends(require_api_key)])
async def api_create_order(payload: CreateOrderRequest) -> dict[str, Any]:
    """Crea un pedido único (10 min por defecto) para embudos y páginas externas."""
    try:
        order = create_payment_order(
            amount=payload.amount,
            currency=payload.currency,
            customer_name=payload.customer_name,
            callback_url=payload.callback_url,
            ttl_minutes=payload.ttl_minutes,
        )
        return {"ok": True, "order": order}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/confirm", dependencies=[Depends(require_api_key)])
async def api_confirm_order(order_id: str) -> dict[str, Any]:
    """Botón 'Ya pagué': valida el pedido contra los pagos recibidos."""
    try:
        return confirm_payment_order(order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/orders/{order_id}", dependencies=[Depends(require_api_key)])
async def api_get_order(order_id: str) -> dict[str, Any]:
    """Consulta rápida (polling cada 4-5s): auto-aprueba al instante si el pago ya llegó."""
    try:
        return confirm_payment_order(order_id, silent_poll=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Pedido no encontrado.") from exc


@app.get("/api/orders", dependencies=[Depends(require_api_key)])
async def api_list_orders(limit: int = 50) -> dict[str, Any]:
    items = list_orders(limit=limit)
    return {"items": items, "count": len(items)}


@app.get("/api/keys/status", dependencies=[Depends(require_panel_session)])
async def api_keys_status() -> dict[str, Any]:
    creds = get_active_credentials()
    if not creds:
        return {"configured": False, "api_key_masked": None, "source": None}
    return {
        "configured": True,
        "api_key_masked": mask_api_key(creds["api_key"]),
        "source": creds["source"],
    }


@app.get("/api/keys/reveal", dependencies=[Depends(require_panel_session)])
async def api_keys_reveal() -> dict[str, Any]:
    """Devuelve API Key y API Secret completos únicamente al administrador autenticado."""
    creds = get_active_credentials()
    if not creds:
        raise HTTPException(status_code=404, detail="No hay credenciales generadas.")
    return {
        "ok": True,
        "api_key": creds["api_key"],
        "api_secret": creds["api_secret"],
        "source": creds["source"],
    }


@app.post("/api/keys/generate", dependencies=[Depends(require_panel_session)])
async def api_keys_generate() -> dict[str, Any]:
    """Genera un nuevo par API Key + API Secret estilo Binance (cifrado con DPAPI en local)."""
    if IS_VERCEL:
        raise HTTPException(
            status_code=400,
            detail="En Vercel configura PREXPE_API_KEY y PREXPE_API_SECRET en Environment Variables.",
        )
    pair = generate_api_credentials()
    return {
        "ok": True,
        "api_key": pair["api_key"],
        "api_secret": pair["api_secret"],
        "note": "Guarda tu API Secret ahora en un lugar seguro; queda cifrado localmente con Windows DPAPI.",
    }


@app.delete("/api/keys", dependencies=[Depends(require_panel_session)])
async def api_keys_revoke() -> dict[str, Any]:
    removed = revoke_api_credentials()
    return {"ok": True, "revoked": removed}


@app.get("/api/integrations/gas", dependencies=[Depends(require_panel_session)])
async def api_gas_status() -> dict[str, Any]:
    url, token = get_gas_config()
    masked = f"{url[:38]}...{url[-12:]}" if len(url) > 55 else url
    return {"configured": bool(url), "url_masked": masked, "has_token": bool(token)}


@app.post("/api/integrations/gas", dependencies=[Depends(require_panel_session)])
async def api_gas_save(payload: GasConfigRequest) -> dict[str, Any]:
    """Guarda la URL/token de Google Apps Script y prueba la conexión."""
    url = payload.url.strip()
    token = payload.token.strip()
    if not url.startswith("https://script.google.com/"):
        raise HTTPException(
            status_code=400,
            detail="La URL debe comenzar con https://script.google.com/",
        )
    try:
        resp = test_gas_connection(url, token)
        if isinstance(resp, dict) and resp.get("ok") is False:
            raise HTTPException(
                status_code=400,
                detail=resp.get("error") or "Google Apps Script rechazó el token.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo conectar: {exc}") from exc

    set_setting("google_apps_script_url", url)
    set_setting("google_apps_script_token", token)
    return {"ok": True, "message": "Google Apps Script conectado y verificado."}


@app.post("/api/integrations/gas/sync", dependencies=[Depends(require_panel_session)])
async def api_gas_sync_all() -> dict[str, Any]:
    """Sincroniza todas las transacciones y pedidos existentes hacia Google Sheets."""
    if not is_gas_enabled():
        raise HTTPException(status_code=400, detail="Configura primero Google Apps Script.")
    txs = list_transactions(limit=500)
    tx_res = push_to_google_apps_script(txs) if txs else {"inserted": 0, "existing": 0}
    orders = list_orders(limit=200)
    synced_orders = 0
    for order in orders:
        try:
            notify_gas_event("create_order", {"order": order})
            synced_orders += 1
        except Exception:
            pass
    return {
        "ok": True,
        "transactions_sent": len(txs),
        "transactions_result": tx_res,
        "orders_synced": synced_orders,
    }


async def require_mobile_token(
    request: Request,
    x_mobile_token: str | None = Header(default=None),
) -> None:
    """Autentica únicamente la app Android con su propio token dedicado (separado del API Key web)."""
    if verify_session_token(request.cookies.get(COOKIE_NAME)):
        return
    expected = (os.getenv("MOBILE_INGEST_TOKEN", "") or get_setting("mobile_ingest_token")).strip()
    if not expected or not x_mobile_token:
        raise HTTPException(status_code=401, detail="X-MOBILE-TOKEN inválido o faltante.")
    if not hmac.compare_digest(x_mobile_token.strip(), expected):
        raise HTTPException(status_code=401, detail="X-MOBILE-TOKEN inválido.")


@app.get("/api/mobile-token/status", dependencies=[Depends(require_panel_session)])
async def mobile_token_status() -> dict[str, Any]:
    tok = (os.getenv("MOBILE_INGEST_TOKEN", "") or get_setting("mobile_ingest_token")).strip()
    if not tok:
        return {"configured": False, "masked": None}
    masked = f"{tok[:10]}...{tok[-4:]}" if len(tok) > 16 else "****"
    return {"configured": True, "masked": masked}


@app.get("/api/mobile-token/reveal", dependencies=[Depends(require_panel_session)])
async def mobile_token_reveal() -> dict[str, Any]:
    tok = (os.getenv("MOBILE_INGEST_TOKEN", "") or get_setting("mobile_ingest_token")).strip()
    if not tok:
        raise HTTPException(status_code=404, detail="No hay token móvil generado.")
    return {"ok": True, "token": tok}


@app.post("/api/mobile-token/generate", dependencies=[Depends(require_panel_session)])
async def mobile_token_generate() -> dict[str, Any]:
    tok = f"mob_prexpe_{secrets.token_hex(20)}"
    set_setting("mobile_ingest_token", tok)
    return {"ok": True, "token": tok}


@app.delete("/api/mobile-token", dependencies=[Depends(require_panel_session)])
async def mobile_token_revoke() -> dict[str, Any]:
    set_setting("mobile_ingest_token", "")
    set_setting("mobile_last_ping", "")
    return {"ok": True}


@app.get("/api/mobile-token/check", dependencies=[Depends(require_panel_session)])
async def mobile_token_check() -> dict[str, Any]:
    """Verifica si el Token Móvil está configurado y si la app Android ya se conectó."""
    tok = (os.getenv("MOBILE_INGEST_TOKEN", "") or get_setting("mobile_ingest_token")).strip()
    if not tok:
        return {"ok": False, "configured": False, "connected": False, "message": "Primero genera un Token Móvil."}
    raw_ping = get_setting("mobile_last_ping")
    if not raw_ping:
        return {
            "ok": True,
            "configured": True,
            "connected": False,
            "message": "Token activo, pero la app aún no ha enviado ninguna prueba ni pago. Presiona 'Guardar y Probar Conexión' en tu celular.",
        }
    try:
        ping = json.loads(raw_ping)
    except Exception:
        ping = {"at": raw_ping}
    return {
        "ok": True,
        "configured": True,
        "connected": True,
        "last_ping": ping,
        "message": f"Conectado correctamente con la app móvil ({ping.get('provider', 'prexpe').upper()}) — última señal: {ping.get('at', '')}.",
    }


@app.post("/api/integrations/push-notification", dependencies=[Depends(require_mobile_token)])
async def api_push_notification(payload: PushNotificationRequest) -> dict[str, Any]:
    """Recibe una notificación de Prexpe desde la app Android, la interpreta y guarda el pago."""
    try:
        lima_now = datetime.now(timezone(timedelta(hours=-5))).isoformat(timespec="seconds")
        set_setting(
            "mobile_last_ping",
            json.dumps(
                {
                    "at": lima_now,
                    "provider": payload.provider,
                    "package": payload.package,
                    "dry_run": payload.dry_run,
                }
            ),
        )
    except Exception:
        pass
    movement, reason = parse_notification(
        payload.title, payload.text, payload.posted_at_ms, payload.package, payload.provider
    )
    if movement is None:
        return {"ok": True, "parsed": False, "saved": False, "reason": reason}
    summary = {
        "amount": movement["amount"],
        "currency": movement["currency"],
        "direction": movement["direction"],
        "tx_date": movement["tx_date"],
        "tx_time": movement.get("tx_time", ""),
    }
    if payload.dry_run:
        return {"ok": True, "parsed": True, "saved": False, "dry_run": True, **summary}
    stats = upsert_transactions([movement])
    auto_confirmed: list[str] = []
    try:
        auto_confirmed = auto_confirm_pending_orders_for_tx(movement)
    except Exception:
        auto_confirmed = []
    return {
        "ok": True,
        "parsed": True,
        "saved": True,
        **summary,
        **stats,
        "auto_confirmed_orders": auto_confirmed,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host=HOST, port=PORT, reload=False)
