"""Motor de verificación automática de pagos contra transacciones de Prexpe."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from cloud_sync import send_webhook_notification
from config import DEFAULT_AMOUNT_TOLERANCE
from storage import (
    create_order,
    find_matching_transaction,
    get_order,
    list_orders,
    log_verification,
    mark_transaction_verified,
    update_order_status,
)


def verify_payment(
    expected_amount: float,
    currency: str = "PEN",
    order_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    reference_text: str | None = None,
    tolerance: float = DEFAULT_AMOUNT_TOLERANCE,
    claim_transaction: bool = True,
    allow_reused: bool = False,
) -> dict[str, Any]:
    """
    Verifica si existe un abono entrante en Prexpe que coincida con el monto y fecha.

    Si `order_id` está presente y `claim_transaction` es True, marca la transacción
    como utilizada para evitar validar dos pedidos distintos con el mismo pago.
    """
    if expected_amount <= 0:
        raise ValueError("El monto esperado debe ser mayor a 0.")

    # Si no se indica fecha, usar la fecha de hoy como referencia mínima opcional
    if date_from:
        datetime.strptime(date_from, "%Y-%m-%d")
    if date_to:
        datetime.strptime(date_to, "%Y-%m-%d")

    match = find_matching_transaction(
        expected_amount=expected_amount,
        currency=currency,
        date_from=date_from,
        date_to=date_to,
        reference_text=reference_text,
        tolerance=tolerance,
        allow_reused=allow_reused,
    )

    if match:
        if order_id and claim_transaction and not match.get("verified_for_order"):
            mark_transaction_verified(match["tx_hash"], order_id)
            match["verified_for_order"] = order_id

        record = log_verification(
            expected_amount=expected_amount,
            currency=currency,
            status="VERIFIED",
            order_id=order_id,
            date_from=date_from,
            date_to=date_to,
            reference_text=reference_text,
            matched_tx_hash=match["tx_hash"],
            notes=f"Pago confirmado: {match['currency']} {match['amount']:.2f} ({match['tx_date']})",
        )
        return {
            "verified": True,
            "status": "VERIFIED",
            "message": "Pago verificado correctamente en Prexpe.",
            "transaction": match,
            "verification": record,
        }

    record = log_verification(
        expected_amount=expected_amount,
        currency=currency,
        status="NOT_FOUND",
        order_id=order_id,
        date_from=date_from,
        date_to=date_to,
        reference_text=reference_text,
        matched_tx_hash=None,
        notes="No se encontró un abono disponible con ese monto y criterio.",
    )
    return {
        "verified": False,
        "status": "NOT_FOUND",
        "message": "No se encontró ninguna transacción entrante disponible que coincida.",
        "transaction": None,
        "verification": record,
    }


def create_payment_order(
    amount: float,
    currency: str = "PEN",
    customer_name: str = "",
    callback_url: str = "",
    ttl_minutes: int = 10,
) -> dict[str, Any]:
    """Crea una orden de pago única válida por `ttl_minutes` (por defecto 10 min)."""
    if amount <= 0:
        raise ValueError("El monto del pedido debe ser mayor a 0.")
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=max(1, ttl_minutes))
    order_id = f"PREX-{now.strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    return create_order(
        {
            "order_id": order_id,
            "amount": round(float(amount), 2),
            "currency": currency.upper(),
            "customer_name": customer_name.strip(),
            "callback_url": callback_url.strip(),
            "status": "PENDING",
            "matched_tx_hash": None,
            "expires_at": expires_at.isoformat(),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
    )


def confirm_payment_order(
    order_id: str,
    tolerance: float = 0.001,
    silent_poll: bool = False,
) -> dict[str, Any]:
    """
    Valida un pedido contra los pagos recibidos:
    - Coincidencia exacta al centavo (tolerance=0.001) para soportar micro-comisiones (+0.01..+0.20).
    - Con silent_poll=True (usado por GET /api/orders/{id} cada 4-5s):
      si el pago ya llegó lo aprueba en automático (ACCEPTED); si aún no llega,
      mantiene PENDING sin ensuciar el historial ni rechazar antes de tiempo.
    """
    order = get_order(order_id)
    if not order:
        raise KeyError(f"Pedido '{order_id}' no encontrado.")

    if order["status"] == "ACCEPTED":
        return {
            "ok": True,
            "order_id": order_id,
            "status": "ACCEPTED",
            "verified": True,
            "message": "Pago aceptado previamente.",
            "order": order,
            "webhook_sent": False,
        }

    now = datetime.now(timezone.utc)
    expires_dt = datetime.fromisoformat(str(order["expires_at"]).replace("Z", "+00:00"))
    grace_expires_dt = expires_dt + timedelta(seconds=15)

    # Margen de ±1 día: las fechas de los pagos vienen en hora de Perú (UTC-5)
    # y los pedidos se guardan en UTC; sin margen, un pago de la noche no coincidiría.
    created_dt = datetime.fromisoformat(str(order["created_at"]).replace("Z", "+00:00"))
    date_from = (created_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    date_to = (now + timedelta(days=1)).strftime("%Y-%m-%d")

    # Siempre buscar primero si ya llegó el abono (incluso en polling o dentro de 15s de gracia).
    if now <= grace_expires_dt:
        match = find_matching_transaction(
            expected_amount=float(order["amount"]),
            currency=str(order["currency"]),
            date_from=date_from,
            date_to=date_to,
            tolerance=tolerance,
            allow_reused=False,
        )
        if match:
            res = verify_payment(
                expected_amount=float(order["amount"]),
                currency=str(order["currency"]),
                order_id=order_id,
                date_from=date_from,
                date_to=date_to,
                tolerance=tolerance,
                claim_transaction=True,
            )
            if res["verified"]:
                tx_hash = res["transaction"]["tx_hash"]
                updated = update_order_status(order_id, "ACCEPTED", matched_tx_hash=tx_hash)
                webhook_payload = {
                    "order_id": order_id,
                    "status": "ACCEPTED",
                    "verified": True,
                    "amount": order["amount"],
                    "currency": order["currency"],
                    "matched_tx_hash": tx_hash,
                }
                webhook_sent = send_webhook_notification(order.get("callback_url", ""), webhook_payload)
                return {
                    "ok": True,
                    "order_id": order_id,
                    "status": "ACCEPTED",
                    "verified": True,
                    "message": "Pago aceptado correctamente.",
                    "transaction": res["transaction"],
                    "order": updated,
                    "webhook_sent": webhook_sent,
                }

    # Mientras no venza el tiempo del pedido, NUNCA rechazar ni ensuciar el historial con NOT_FOUND.
    if now <= expires_dt:
        return {
            "ok": True,
            "order_id": order_id,
            "status": "PENDING",
            "verified": False,
            "message": "Esperando confirmación del pago...",
            "order": order,
            "webhook_sent": False,
        }

    # Tiempo vencido y no llegó el pago: marcar EXPIRED una sola vez.
    if order.get("status") not in ("EXPIRED", "REJECTED"):
        log_verification(
            expected_amount=float(order["amount"]),
            currency=str(order["currency"]),
            status="NOT_FOUND",
            order_id=order_id,
            date_from=date_from,
            date_to=date_to,
            notes="Tiempo de pago expirado sin abono.",
        )
    updated = update_order_status(order_id, "EXPIRED")
    webhook_payload = {
        "order_id": order_id,
        "status": "REJECTED",
        "reason": "EXPIRED",
        "verified": False,
        "amount": order["amount"],
        "currency": order["currency"],
    }
    webhook_sent = send_webhook_notification(order.get("callback_url", ""), webhook_payload)
    return {
        "ok": False,
        "order_id": order_id,
        "status": "REJECTED",
        "reason": "EXPIRED",
        "verified": False,
        "message": "Tiempo de pago expirado. Pago rechazado.",
        "order": updated,
        "webhook_sent": webhook_sent,
    }


def auto_confirm_pending_orders_for_tx(
    movement: dict[str, Any],
    tolerance: float = 0.001,
) -> list[str]:
    """Al llegar un abono (IN), aprueba al instante cualquier pedido activo con el monto exacto."""
    if str(movement.get("direction", "")).upper() != "IN":
        return []
    tx_amount = float(movement.get("amount") or 0)
    tx_currency = str(movement.get("currency") or "PEN").upper()
    if tx_amount <= 0:
        return []

    now = datetime.now(timezone.utc)
    confirmed: list[str] = []
    for order in list_orders(limit=50):
        st = str(order.get("status", "")).upper()
        if st == "ACCEPTED":
            continue
        if st not in ("PENDING", "REJECTED"):
            continue
        try:
            exp_dt = datetime.fromisoformat(str(order.get("expires_at", "")).replace("Z", "+00:00"))
            if now > exp_dt + timedelta(seconds=15):
                continue
        except Exception:
            continue
        if str(order.get("currency", "PEN")).upper() != tx_currency:
            continue
        if abs(float(order.get("amount") or 0) - tx_amount) > tolerance:
            continue
        oid = str(order.get("order_id") or "")
        if not oid:
            continue
        res = confirm_payment_order(oid, tolerance=tolerance, silent_poll=True)
        if res.get("verified"):
            confirmed.append(oid)
            break
    return confirmed
