"""Gestor de sesión persistente y extractor de transacciones de Prexpe."""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page, Playwright, Response

from config import (
    AUTO_SYNC_INTERVAL_SECONDS,
    KEEP_ALIVE_INTERVAL_SECONDS,
    PREXPE_APP_URL,
    PROFILE_DIR,
    SELECTORS_OVERRIDE_PATH,
    ensure_directories,
)
from storage import upsert_transactions

_AMOUNT_RE = re.compile(
    r"(?P<sign>[+-])?\s*(?P<curr>S/|PEN|USD|US\$|\$)?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+(?:\.\d{2}))",
    re.IGNORECASE,
)
_DATE_DMY_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{2,4})\b")
_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def parse_date_from_text(text: str) -> tuple[str, str]:
    """Extrae fecha normalizada YYYY-MM-DD y texto crudo encontrado."""
    lower = text.lower()
    today = datetime.now()
    if "hoy" in lower:
        return today.strftime("%Y-%m-%d"), "hoy"
    if "ayer" in lower:
        return (today - timedelta(days=1)).strftime("%Y-%m-%d"), "ayer"

    iso_match = _DATE_ISO_RE.search(text)
    if iso_match:
        raw = iso_match.group(0)
        return raw, raw

    dmy_match = _DATE_DMY_RE.search(text)
    if dmy_match:
        day, month, year = dmy_match.groups()
        if len(year) == 2:
            year = f"20{year}"
        return f"{year}-{month}-{day}", dmy_match.group(0)

    return today.strftime("%Y-%m-%d"), ""


def parse_amount_and_direction(text: str) -> tuple[float, str, str] | None:
    """Extrae (monto_positivo, moneda, dirección IN/OUT) de una línea de movimiento."""
    match = _AMOUNT_RE.search(text)
    if not match:
        return None

    sign = match.group("sign") or ""
    curr_raw = (match.group("curr") or "").upper()
    num_str = match.group("num").replace(",", "")
    amount = round(float(num_str), 2)
    if amount <= 0:
        return None

    currency = "USD" if curr_raw in ("USD", "US$", "$") else "PEN"
    lower = text.lower()
    if sign == "-" or any(w in lower for w in ("enviaste", "pago a", "retiro", "compra", "débito", "debito")):
        direction = "OUT"
    else:
        direction = "IN"

    return amount, currency, direction


def _extract_from_json_payload(payload: Any) -> list[dict[str, Any]]:
    """Busca recursivamente listas de movimientos dentro de respuestas JSON de la web."""
    results: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for elem in node:
                if isinstance(elem, dict):
                    keys = {str(k).lower(): k for k in elem.keys()}
                    amount_key = next(
                        (keys[k] for k in ("amount", "monto", "importe", "value", "total") if k in keys),
                        None,
                    )
                    date_key = next(
                        (keys[k] for k in ("date", "fecha", "createdat", "created_at", "txdate") if k in keys),
                        None,
                    )
                    if amount_key is not None and date_key is not None:
                        try:
                            raw_val = float(str(elem[amount_key]).replace(",", "").strip())
                        except ValueError:
                            raw_val = 0.0
                        if raw_val != 0:
                            raw_date = str(elem[date_key])
                            tx_date, _ = parse_date_from_text(raw_date)
                            desc_key = next(
                                (keys[k] for k in ("description", "descripcion", "detalle", "concepto", "title", "nombre") if k in keys),
                                None,
                            )
                            curr_key = next(
                                (keys[k] for k in ("currency", "moneda") if k in keys),
                                None,
                            )
                            desc = str(elem.get(desc_key, "")) if desc_key else ""
                            curr = str(elem.get(curr_key, "PEN")).upper() if curr_key else "PEN"
                            if curr in ("S/", "SOLES"):
                                curr = "PEN"
                            direction = "OUT" if raw_val < 0 else "IN"
                            results.append(
                                {
                                    "tx_date": tx_date,
                                    "tx_datetime_raw": raw_date,
                                    "description": desc[:200],
                                    "amount": abs(round(raw_val, 2)),
                                    "currency": curr,
                                    "direction": direction,
                                    "raw_text": json.dumps(elem, ensure_ascii=False)[:400],
                                    "source": "api_intercept",
                                }
                            )
                walk(elem)
        elif isinstance(node, dict):
            for val in node.values():
                walk(val)

    walk(payload)
    return results


class PrexpeSessionManager:
    """Mantiene una sesión persistente de Chromium en Prexpe sin cerrar sesión nunca."""

    def __init__(self) -> None:
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()
        self._keep_alive_task: asyncio.Task[None] | None = None
        self._intercepted_buffer: list[dict[str, Any]] = []

        self.status: str = "DISCONNECTED"  # DISCONNECTED | NEEDS_LOGIN | ACTIVE
        self.last_sync_at: str | None = None
        self.last_error: str | None = None
        self.last_url: str | None = None
        self.last_sync_stats: dict[str, int] = {"inserted": 0, "existing": 0}

    def get_state(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "last_sync_at": self.last_sync_at,
            "last_error": self.last_error,
            "last_url": self.last_url,
            "last_sync_stats": self.last_sync_stats,
            "profile_dir": str(PROFILE_DIR),
        }

    async def _ensure_browser_open(self, headless: bool = False) -> None:
        """Asegura que el contexto persistente y la página sigan abiertos."""
        from playwright.async_api import async_playwright

        ensure_directories()
        context_alive = False
        if self._context is not None:
            try:
                _ = self._context.pages
                context_alive = True
            except Exception:
                context_alive = False
                self._context = None
                self._page = None

        if not context_alive:
            if self._pw is not None:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
            self._pw = await async_playwright().start()
            use_headless = headless or (os.name != "nt" and not os.getenv("DISPLAY"))
            self._context = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                headless=use_headless,
                viewport={"width": 1280, "height": 840},
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )

        assert self._context is not None
        if self._page is None or self._page.is_closed():
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            self._page.on("response", self._on_response)

    async def start(self, headless: bool = False) -> dict[str, Any]:
        """Inicia o recupera el navegador persistente en https://app.prexpe.com.pe/."""
        async with self._lock:
            try:
                await self._ensure_browser_open(headless=headless)
                assert self._page is not None
                if "prexpe.com.pe" not in (self._page.url or ""):
                    await self._page.goto(PREXPE_APP_URL, wait_until="domcontentloaded", timeout=30000)
                await self._page.bring_to_front()
                await asyncio.sleep(2)
                await self._refresh_login_state()
                self.last_error = None
            except Exception as exc:
                self.status = "DISCONNECTED"
                self.last_error = f"Error al abrir Prexpe: {exc}"

            if self._keep_alive_task is None or self._keep_alive_task.done():
                self._keep_alive_task = asyncio.create_task(self._background_loop())

            return self.get_state()

    async def login_with_credentials(self, document: str, password: str) -> dict[str, Any]:
        """Inicia sesión en Prexpe desde el panel, activa keep-alive 24/7 y sincroniza al instante."""
        async with self._lock:
            try:
                await self._ensure_browser_open(headless=False)
                assert self._page is not None
                if "app.prexpe.com.pe" not in (self._page.url or ""):
                    await self._page.goto(PREXPE_APP_URL, wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(1.5)

                await self._refresh_login_state()
                if self.status != "ACTIVE":
                    user_input = self._page.locator('input[name="user"]').first
                    pass_input = self._page.locator('input[name="pass"]').first
                    submit_btn = self._page.locator('button[type="submit"]').first

                    await user_input.fill(document.strip())
                    await pass_input.fill(password)
                    await submit_btn.click()
                    await asyncio.sleep(4)
                    await self._refresh_login_state()

                if self._keep_alive_task is None or self._keep_alive_task.done():
                    self._keep_alive_task = asyncio.create_task(self._background_loop())

                if self.status == "ACTIVE":
                    self.last_error = None
                    # Sincronizar inmediatamente fuera del lock
                else:
                    body_text = await self._page.locator("body").inner_text()
                    snippet = " ".join(body_text.split())[:220]
                    return {
                        "ok": False,
                        "message": "Prexpe aún solicita validación (verifica tus datos o si requiere reCAPTCHA/código).",
                        "page_hint": snippet,
                        "state": self.get_state(),
                    }
            except Exception as exc:
                self.last_error = f"Error al iniciar sesión: {exc}"
                return {"ok": False, "message": self.last_error, "state": self.get_state()}

        sync_res = await self.sync_transactions()
        return {
            "ok": True,
            "message": "Sesión iniciada y sincronización automática 24/7 activada.",
            "sync": sync_res,
            "state": self.get_state(),
        }

    async def get_screenshot_bytes(self) -> bytes | None:
        """Captura la vista actual de la página de Prexpe para mostrarla en el panel."""
        async with self._lock:
            if self._page is None or self._page.is_closed():
                return None
            try:
                return await self._page.screenshot(type="png")
            except Exception:
                return None

    async def _on_response(self, response: Response) -> None:
        """Captura respuestas JSON de la app para extraer movimientos automáticamente."""
        try:
            if "prexpe.com.pe" not in response.url:
                return
            ctype = response.headers.get("content-type", "")
            if "application/json" not in ctype:
                return
            data = await response.json()
            extracted = _extract_from_json_payload(data)
            if extracted:
                self._intercepted_buffer.extend(extracted)
        except Exception:
            pass

    async def _refresh_login_state(self) -> None:
        """Detecta si estamos en el formulario de login o ya dentro de la cuenta."""
        if self._page is None or self._page.is_closed():
            self.status = "DISCONNECTED"
            return

        self.last_url = self._page.url
        try:
            is_login_form = await self._page.locator('input[name="user"], input[name="pass"]').count() > 0
            self.status = "NEEDS_LOGIN" if is_login_form else "ACTIVE"
        except Exception:
            self.status = "NEEDS_LOGIN"

    async def sync_transactions(self) -> dict[str, Any]:
        """Extrae transacciones desde el DOM y respuestas JSON interceptadas."""
        async with self._lock:
            if self._page is None or self._page.is_closed():
                try:
                    await self._ensure_browser_open(headless=False)
                    assert self._page is not None
                    if "prexpe.com.pe" not in (self._page.url or ""):
                        await self._page.goto(PREXPE_APP_URL, wait_until="domcontentloaded", timeout=30000)
                        await asyncio.sleep(2)
                except Exception as exc:
                    return {"ok": False, "error": f"No se pudo reconectar el navegador: {exc}", "state": self.get_state()}

            await self._refresh_login_state()
            if self.status != "ACTIVE":
                return {
                    "ok": False,
                    "error": "Inicia sesión manualmente en la ventana de Prexpe primero.",
                    "state": self.get_state(),
                }

            extracted: list[dict[str, Any]] = []
            if self._intercepted_buffer:
                extracted.extend(self._intercepted_buffer)
                self._intercepted_buffer.clear()

            dom_items = await self._extract_from_dom()
            extracted.extend(dom_items)

            stats = upsert_transactions(extracted) if extracted else {"inserted": 0, "existing": 0}
            self.last_sync_at = datetime.now().isoformat(timespec="seconds")
            self.last_sync_stats = stats
            self.last_error = None
            return {
                "ok": True,
                "found_in_page": len(extracted),
                "stats": stats,
                "state": self.get_state(),
            }

    async def _extract_from_dom(self) -> list[dict[str, Any]]:
        """Extrae filas/tarjetas de movimientos visibles en el DOM de Prexpe."""
        assert self._page is not None
        custom_selector = None
        if SELECTORS_OVERRIDE_PATH.exists():
            try:
                cfg = json.loads(SELECTORS_OVERRIDE_PATH.read_text(encoding="utf-8"))
                custom_selector = cfg.get("row_selector")
            except Exception:
                custom_selector = None

        selector = custom_selector or (
            "table tbody tr, [class*='transaction'], [class*='movement'], "
            "[class*='movimiento'], [class*='activity'], [role='row']"
        )

        raw_blocks: list[str] = await self._page.evaluate(
            """(sel) => {
                const nodes = Array.from(document.querySelectorAll(sel));
                const seen = new Set();
                const out = [];
                for (const n of nodes) {
                    const text = (n.innerText || '').trim().replace(/\\s+/g, ' ');
                    if (text.length >= 6 && text.length <= 400 && !seen.has(text)) {
                        seen.add(text);
                        out.push(text);
                    }
                }
                return out;
            }""",
            selector,
        )

        parsed: list[dict[str, Any]] = []
        for block in raw_blocks:
            amount_info = parse_amount_and_direction(block)
            if not amount_info:
                continue
            amount, currency, direction = amount_info
            tx_date, raw_date = parse_date_from_text(block)
            parsed.append(
                {
                    "tx_date": tx_date,
                    "tx_datetime_raw": raw_date,
                    "description": block[:180],
                    "amount": amount,
                    "currency": currency,
                    "direction": direction,
                    "raw_text": block,
                    "source": "dom",
                }
            )
        return parsed

    async def _background_loop(self) -> None:
        """Mantiene la sesión viva (keep-alive) y sincroniza movimientos periódicamente."""
        elapsed_sync = 0
        while True:
            await asyncio.sleep(KEEP_ALIVE_INTERVAL_SECONDS)
            elapsed_sync += KEEP_ALIVE_INTERVAL_SECONDS
            try:
                if self._page is None or self._page.is_closed():
                    self.status = "DISCONNECTED"
                    continue

                await self._refresh_login_state()
                if self.status == "ACTIVE":
                    # Keep-alive suave: evita timeout de inactividad sin cerrar nunca sesión
                    await self._page.evaluate("() => window.dispatchEvent(new Event('mousemove'))")
                    if elapsed_sync >= AUTO_SYNC_INTERVAL_SECONDS:
                        elapsed_sync = 0
                        await self._page.reload(wait_until="domcontentloaded", timeout=25000)
                        await asyncio.sleep(2)
                        await self.sync_transactions()
            except Exception as exc:
                self.last_error = f"Keep-alive aviso: {exc}"

    async def shutdown_browser_only(self) -> None:
        """Cierra la app local preservando cookies/perfil en disco (NUNCA cierra sesión en Prexpe)."""
        if self._keep_alive_task:
            self._keep_alive_task.cancel()
        if self._context:
            await self._context.close()
            self._context = None
            self._page = None
        if self._pw:
            await self._pw.stop()
            self._pw = None
        self.status = "DISCONNECTED"
