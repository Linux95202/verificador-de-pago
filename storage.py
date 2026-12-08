"""Persistencia en SQLite para transacciones de Prexpe y auditoría de verificaciones."""

import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from cloud_sync import (
    is_gas_enabled,
    is_supabase_enabled,
    notify_gas_event,
    push_to_google_apps_script,
    sb_create_order,
    sb_find_matching_transaction,
    sb_get_order,
    sb_get_panel_user,
    sb_get_setting,
    sb_has_any_panel_user,
    sb_list_orders,
    sb_list_transactions,
    sb_list_verifications,
    sb_log_verification,
    sb_mark_transaction_verified,
    sb_set_setting,
    sb_update_order,
    sb_upsert_panel_user,
    sb_upsert_transactions,
)
from config import DB_PATH, IS_VERCEL, ensure_directories


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_tx_hash(
    tx_date: str,
    amount: float,
    currency: str,
    direction: str,
    description: str,
) -> str:
    """Genera un identificador determinista para evitar duplicar transacciones."""
    payload = f"{tx_date}|{amount:.2f}|{currency.upper()}|{direction.upper()}|{description.strip().lower()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    ensure_directories()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Inicializa las tablas locales (si no estamos en Vercel serverless)."""
    if IS_VERCEL or is_supabase_enabled():
        return
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tx_hash TEXT NOT NULL UNIQUE,
                tx_date TEXT NOT NULL,
                tx_datetime_raw TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                amount REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'PEN',
                direction TEXT NOT NULL DEFAULT 'IN',
                raw_text TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'dom',
                first_seen_at TEXT NOT NULL,
                verified_for_order TEXT DEFAULT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tx_amount_date
                ON transactions (amount, tx_date, direction);

            CREATE TABLE IF NOT EXISTS payment_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT DEFAULT NULL,
                expected_amount REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'PEN',
                date_from TEXT DEFAULT NULL,
                date_to TEXT DEFAULT NULL,
                reference_text TEXT DEFAULT NULL,
                status TEXT NOT NULL,
                matched_tx_hash TEXT DEFAULT NULL,
                notes TEXT NOT NULL DEFAULT '',
                verified_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS payment_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL UNIQUE,
                amount REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'PEN',
                customer_name TEXT NOT NULL DEFAULT '',
                callback_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'PENDING',
                matched_tx_hash TEXT DEFAULT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS panel_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )


def _normalize_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        tx_date = str(item.get("tx_date") or datetime.now().strftime("%Y-%m-%d"))
        amount = round(float(item["amount"]), 2)
        currency = str(item.get("currency") or "PEN").upper()
        direction = str(item.get("direction") or "IN").upper()
        description = str(item.get("description") or "").strip()
        tx_hash = item.get("tx_hash") or compute_tx_hash(
            tx_date, amount, currency, direction, description
        )
        normalized.append(
            {
                "tx_hash": tx_hash,
                "tx_date": tx_date,
                "tx_datetime_raw": str(item.get("tx_datetime_raw") or ""),
                "description": description,
                "amount": amount,
                "currency": currency,
                "direction": direction,
                "raw_text": str(item.get("raw_text") or ""),
                "source": str(item.get("source") or "dom"),
            }
        )
    return normalized


def upsert_transactions(items: list[dict[str, Any]]) -> dict[str, int]:
    """Inserta transacciones nuevas en Supabase o SQLite y las envía a Google Apps Script."""
    normalized = _normalize_items(items)
    if not normalized:
        return {"inserted": 0, "existing": 0}

    if is_supabase_enabled():
        res = sb_upsert_transactions(normalized)
    else:
        inserted = 0
        existing = 0
        now = _utc_now_iso()
        with get_connection() as conn:
            for item in normalized:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO transactions (
                        tx_hash, tx_date, tx_datetime_raw, description,
                        amount, currency, direction, raw_text, source, first_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["tx_hash"],
                        item["tx_date"],
                        item["tx_datetime_raw"],
                        item["description"],
                        item["amount"],
                        item["currency"],
                        item["direction"],
                        item["raw_text"],
                        item["source"],
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                else:
                    existing += 1
        res = {"inserted": inserted, "existing": existing}

    if is_gas_enabled():
        try:
            push_to_google_apps_script(normalized)
        except Exception:
            pass
    return res


def list_transactions(
    limit: int = 100,
    direction: str | None = None,
    only_unclaimed: bool = False,
) -> list[dict[str, Any]]:
    if is_supabase_enabled():
        return sb_list_transactions(limit=limit, direction=direction, only_unclaimed=only_unclaimed)

    query = "SELECT * FROM transactions WHERE 1=1"
    params: list[Any] = []
    if direction:
        query += " AND direction = ?"
        params.append(direction.upper())
    if only_unclaimed:
        query += " AND verified_for_order IS NULL"
    query += " ORDER BY tx_date DESC, id DESC LIMIT ?"
    params.append(limit)

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def find_matching_transaction(
    expected_amount: float,
    currency: str = "PEN",
    date_from: str | None = None,
    date_to: str | None = None,
    reference_text: str | None = None,
    tolerance: float = 0.01,
    allow_reused: bool = False,
) -> dict[str, Any] | None:
    """Busca una transacción entrante que coincida con el monto, moneda y fecha."""
    if is_supabase_enabled():
        return sb_find_matching_transaction(
            expected_amount=expected_amount,
            currency=currency,
            date_from=date_from,
            date_to=date_to,
            reference_text=reference_text,
            tolerance=tolerance,
            allow_reused=allow_reused,
        )

    query = """
        SELECT * FROM transactions
        WHERE direction = 'IN'
          AND UPPER(currency) = UPPER(?)
          AND ABS(amount - ?) <= ?
    """
    params: list[Any] = [currency, round(expected_amount, 2), tolerance]

    if not allow_reused:
        query += " AND verified_for_order IS NULL"
    if date_from:
        query += " AND tx_date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND tx_date <= ?"
        params.append(date_to)
    if reference_text:
        query += " AND (LOWER(description) LIKE ? OR LOWER(raw_text) LIKE ?)"
        like = f"%{reference_text.strip().lower()}%"
        params.extend([like, like])

    query += " ORDER BY tx_date DESC, id DESC LIMIT 1"

    with get_connection() as conn:
        row = conn.execute(query, params).fetchone()
    return dict(row) if row else None


def mark_transaction_verified(tx_hash: str, order_id: str) -> None:
    if is_supabase_enabled():
        sb_mark_transaction_verified(tx_hash, order_id)
        return

    with get_connection() as conn:
        conn.execute(
            "UPDATE transactions SET verified_for_order = ? WHERE tx_hash = ?",
            (order_id, tx_hash),
        )


def log_verification(
    expected_amount: float,
    currency: str,
    status: str,
    order_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    reference_text: str | None = None,
    matched_tx_hash: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    if is_supabase_enabled():
        return sb_log_verification(
            {
                "order_id": order_id,
                "expected_amount": round(expected_amount, 2),
                "currency": currency.upper(),
                "date_from": date_from,
                "date_to": date_to,
                "reference_text": reference_text,
                "status": status,
                "matched_tx_hash": matched_tx_hash,
                "notes": notes,
            }
        )

    now = _utc_now_iso()
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO payment_verifications (
                order_id, expected_amount, currency, date_from, date_to,
                reference_text, status, matched_tx_hash, notes, verified_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                round(expected_amount, 2),
                currency.upper(),
                date_from,
                date_to,
                reference_text,
                status,
                matched_tx_hash,
                notes,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM payment_verifications WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return dict(row)


def list_verifications(limit: int = 50) -> list[dict[str, Any]]:
    if is_supabase_enabled():
        return sb_list_verifications(limit=limit)

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM payment_verifications ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def create_order(order: dict[str, Any]) -> dict[str, Any]:
    if is_gas_enabled():
        try:
            notify_gas_event("create_order", {"order": order})
        except Exception:
            pass

    if is_supabase_enabled():
        return sb_create_order(order)

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO payment_orders (
                order_id, amount, currency, customer_name, callback_url,
                status, matched_tx_hash, expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order["order_id"],
                round(float(order["amount"]), 2),
                order["currency"].upper(),
                order.get("customer_name", ""),
                order.get("callback_url", ""),
                order.get("status", "PENDING"),
                order.get("matched_tx_hash"),
                order["expires_at"],
                order["created_at"],
                order["updated_at"],
            ),
        )
        row = conn.execute(
            "SELECT * FROM payment_orders WHERE order_id = ?", (order["order_id"],)
        ).fetchone()
    return dict(row)


def get_order(order_id: str) -> dict[str, Any] | None:
    if is_supabase_enabled():
        return sb_get_order(order_id)

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM payment_orders WHERE order_id = ?", (order_id,)
        ).fetchone()
    return dict(row) if row else None


def update_order_status(
    order_id: str,
    status: str,
    matched_tx_hash: str | None = None,
) -> dict[str, Any] | None:
    now = _utc_now_iso()
    if is_supabase_enabled():
        updated = sb_update_order(
            order_id,
            {"status": status, "matched_tx_hash": matched_tx_hash, "updated_at": now},
        )
    else:
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE payment_orders
                   SET status = ?, matched_tx_hash = COALESCE(?, matched_tx_hash), updated_at = ?
                 WHERE order_id = ?
                """,
                (status, matched_tx_hash, now, order_id),
            )
            row = conn.execute(
                "SELECT * FROM payment_orders WHERE order_id = ?", (order_id,)
            ).fetchone()
        updated = dict(row) if row else None

    if is_gas_enabled():
        try:
            notify_gas_event(
                "order_status",
                {
                    "order_id": order_id,
                    "status": status,
                    "matched_tx_hash": matched_tx_hash or "",
                    "updated_at": now,
                },
            )
        except Exception:
            pass
    return updated


def list_orders(limit: int = 50) -> list[dict[str, Any]]:
    if is_supabase_enabled():
        return sb_list_orders(limit=limit)

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM payment_orders ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_panel_user(username: str) -> dict[str, Any] | None:
    if is_supabase_enabled():
        return sb_get_panel_user(username)

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM panel_users WHERE username = ?", (username,)
        ).fetchone()
    return dict(row) if row else None


def has_any_panel_user() -> bool:
    if is_supabase_enabled():
        return sb_has_any_panel_user()

    with get_connection() as conn:
        row = conn.execute("SELECT id FROM panel_users LIMIT 1").fetchone()
    return row is not None


def upsert_panel_user(username: str, password_hash: str) -> None:
    if is_supabase_enabled():
        sb_upsert_panel_user(username, password_hash)
        return

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO panel_users (username, password_hash, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                password_hash = excluded.password_hash,
                updated_at = excluded.updated_at
            """,
            (username, password_hash, now),
        )


def get_local_setting(key: str) -> str:
    if not DB_PATH.exists():
        return ""
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else ""


def get_setting(key: str) -> str:
    if is_supabase_enabled():
        return sb_get_setting(key)
    return get_local_setting(key)


def set_setting(key: str, value: str) -> None:
    if is_supabase_enabled():
        sb_set_setting(key, value)
        return

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, now),
        )
