"""Pruebas unitarias y de integración para el Verificador de Pagos Prexpe."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api_auth
import cloud_sync
import config
import storage
from app import app
from security import protect_secret, unprotect_secret
from verifier import verify_payment


class TestPrexpeVerificador(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmp.name) / "test_prexpe.db"
        self._creds_path = Path(self._tmp.name) / "test_creds.dpapi"
        self._patch_storage = patch.object(storage, "DB_PATH", self._db_path)
        self._patch_config = patch.object(config, "DB_PATH", self._db_path)
        self._patch_creds = patch.object(api_auth, "CREDS_FILE", self._creds_path)
        self._patch_sb = patch.object(cloud_sync, "SUPABASE_URL", "")
        self._patch_gas = patch.object(cloud_sync, "GOOGLE_APPS_SCRIPT_URL", "")
        self._patch_storage.start()
        self._patch_config.start()
        self._patch_creds.start()
        self._patch_sb.start()
        self._patch_gas.start()
        storage.init_db()

    def tearDown(self) -> None:
        self._patch_gas.stop()
        self._patch_sb.stop()
        self._patch_creds.stop()
        self._patch_storage.stop()
        self._patch_config.stop()
        self._tmp.cleanup()

    def test_dpapi_encrypt_decrypt(self) -> None:
        secret = "MiClaveSecreta123!"
        encrypted = protect_secret(secret)
        self.assertNotEqual(encrypted, secret)
        self.assertEqual(unprotect_secret(encrypted), secret)

    def test_verify_payment_and_prevent_double_claim(self) -> None:
        storage.upsert_transactions(
            [
                {
                    "tx_date": "2026-12-07",
                    "description": "Transferencia de Juan Perez",
                    "amount": 150.00,
                    "currency": "PEN",
                    "direction": "IN",
                }
            ]
        )
        res1 = verify_payment(
            expected_amount=150.00,
            currency="PEN",
            order_id="ORD-001",
            date_from="2026-12-07",
            date_to="2026-12-07",
        )
        self.assertTrue(res1["verified"])
        self.assertEqual(res1["transaction"]["verified_for_order"], "ORD-001")

        # Segundo pedido con el mismo monto no debe reutilizar el mismo abono
        res2 = verify_payment(
            expected_amount=150.00,
            currency="PEN",
            order_id="ORD-002",
            date_from="2026-12-07",
            date_to="2026-12-07",
        )
        self.assertFalse(res2["verified"])

    def test_api_endpoints(self) -> None:
        storage.upsert_transactions(
            [
                {
                    "tx_date": "2026-12-07",
                    "description": "Abono cliente Maria",
                    "amount": 75.50,
                    "currency": "PEN",
                    "direction": "IN",
                }
            ]
        )
        client = TestClient(app)
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])

        verify = client.post(
            "/api/verify",
            json={"expected_amount": 75.50, "currency": "PEN", "order_id": "ORD-99"},
        )
        self.assertEqual(verify.status_code, 200)
        self.assertTrue(verify.json()["verified"])

    def test_funnel_order_create_and_confirm_accept_reject(self) -> None:
        from datetime import datetime, timezone

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        storage.upsert_transactions(
            [
                {
                    "tx_date": today,
                    "description": "Yape cliente embudo",
                    "amount": 99.00,
                    "currency": "PEN",
                    "direction": "IN",
                }
            ]
        )
        client = TestClient(app)

        # 1. Crear pedido que coincide -> ACCEPTED
        c1 = client.post(
            "/api/orders/create",
            json={"amount": 99.00, "currency": "PEN", "customer_name": "Carlos", "ttl_minutes": 10},
        )
        self.assertEqual(c1.status_code, 200)
        order1 = c1.json()["order"]["order_id"]

        conf1 = client.post(f"/api/orders/{order1}/confirm")
        self.assertEqual(conf1.status_code, 200)
        self.assertEqual(conf1.json()["status"], "ACCEPTED")
        self.assertTrue(conf1.json()["verified"])

        # 2. Crear pedido sin abono aún -> sigue PENDING (no rechaza antes de tiempo ni llena NOT_FOUND)
        c2 = client.post(
            "/api/orders/create",
            json={"amount": 250.00, "currency": "PEN", "customer_name": "Ana", "ttl_minutes": 10},
        )
        order2 = c2.json()["order"]["order_id"]
        conf2 = client.post(f"/api/orders/{order2}/confirm")
        self.assertEqual(conf2.status_code, 200)
        self.assertEqual(conf2.json()["status"], "PENDING")
        self.assertFalse(conf2.json()["verified"])

        # Si el tiempo del pedido ya venció -> entonces sí pasa a REJECTED (EXPIRED)
        with storage.get_connection() as conn:
            conn.execute(
                "UPDATE payment_orders SET expires_at = ? WHERE order_id = ?",
                ("2020-01-01T00:00:00+00:00", order2),
            )
        conf2_exp = client.post(f"/api/orders/{order2}/confirm")
        self.assertEqual(conf2_exp.status_code, 200)
        self.assertEqual(conf2_exp.json()["status"], "REJECTED")
        self.assertFalse(conf2_exp.json()["verified"])

        # 3. Auto-verificación silenciosa en GET /api/orders/{id} (con micro-comisión exacta)
        c3 = client.post(
            "/api/orders/create",
            json={"amount": 50.13, "currency": "PEN", "customer_name": "Luis", "ttl_minutes": 5},
        )
        order3 = c3.json()["order"]["order_id"]
        # Antes de llegar el pago: sigue PENDING sin rechazar
        poll1 = client.get(f"/api/orders/{order3}")
        self.assertEqual(poll1.status_code, 200)
        self.assertEqual(poll1.json()["status"], "PENDING")
        self.assertFalse(poll1.json()["verified"])

        # Llega otro monto distinto (50.14): NO debe coincidir con 50.13
        storage.upsert_transactions(
            [{"tx_date": today, "description": "Otro cliente", "amount": 50.14, "currency": "PEN", "direction": "IN"}]
        )
        poll2 = client.get(f"/api/orders/{order3}")
        self.assertEqual(poll2.json()["status"], "PENDING")

        # Llega el monto exacto (50.13): se aprueba solo en automático
        storage.upsert_transactions(
            [{"tx_date": today, "description": "Luis pago", "amount": 50.13, "currency": "PEN", "direction": "IN"}]
        )
        poll3 = client.get(f"/api/orders/{order3}")
        self.assertEqual(poll3.json()["status"], "ACCEPTED")
        self.assertTrue(poll3.json()["verified"])

    def test_binance_style_hmac_auth(self) -> None:
        import json
        import time
        import api_auth

        creds_file = Path(self._tmp.name) / "api_credentials.dpapi"
        with patch.object(api_auth, "CREDS_FILE", creds_file):
            pair = api_auth.generate_api_credentials()
            client = TestClient(app)

            # Sin credenciales -> 401 cuando se envía X-API-KEY inválida
            bad = client.post(
                "/api/orders/create",
                json={"amount": 25.00, "currency": "PEN"},
                headers={"X-API-KEY": "pk_invalida"},
            )
            self.assertEqual(bad.status_code, 401)

            # Con firma HMAC-SHA256 estilo Binance válida -> 200 OK
            body_str = json.dumps({"amount": 25.00, "currency": "PEN"})
            ts = str(int(time.time() * 1000))
            sig = api_auth.compute_hmac_signature(
                pair["api_secret"], ts, "POST", "/api/orders/create", body_str
            )
            ok_res = client.post(
                "/api/orders/create",
                content=body_str,
                headers={
                    "Content-Type": "application/json",
                    "X-API-KEY": pair["api_key"],
                    "X-TIMESTAMP": ts,
                    "X-SIGNATURE": sig,
                },
            )
            self.assertEqual(ok_res.status_code, 200)
            self.assertTrue(ok_res.json()["ok"])

    def test_panel_auth_login_and_change_password(self) -> None:
        client = TestClient(app)

        # No existe endpoint público de creación de usuarios
        setup = client.post(
            "/api/auth/setup",
            json={"username": "otro", "password": "ClaveInicial123"},
        )
        self.assertEqual(setup.status_code, 404)

        # Login con el único usuario admin inicial
        ok_init = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "admin2027"},
        )
        self.assertEqual(ok_init.status_code, 200)

        # Cambiar contraseña desde el panel autenticado
        chg = client.post(
            "/api/auth/change-password",
            json={"current_password": "admin2027", "new_password": "NuevaClaveSegura456"},
        )
        self.assertEqual(chg.status_code, 200)
        self.assertTrue(chg.json()["ok"])

        # Logout y login con la nueva contraseña
        client.post("/api/auth/logout")
        bad_login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "admin2027"},
        )
        self.assertEqual(bad_login.status_code, 401)

        ok_login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "NuevaClaveSegura456"},
        )
        self.assertEqual(ok_login.status_code, 200)
        self.assertTrue(ok_login.json()["ok"])

    def test_gas_integration_from_panel(self) -> None:
        client = TestClient(app)
        client.post("/api/auth/login", json={"username": "admin", "password": "admin2027"})

        with patch("app.test_gas_connection", return_value={"ok": True, "inserted": 0}):
            save_res = client.post(
                "/api/integrations/gas",
                json={
                    "url": "https://script.google.com/macros/s/TEST123/exec",
                    "token": "tok_secreto",
                },
            )
            self.assertEqual(save_res.status_code, 200)
            self.assertTrue(save_res.json()["ok"])

        st = client.get("/api/integrations/gas")
        self.assertEqual(st.status_code, 200)
        self.assertTrue(st.json()["configured"])

    def test_notification_parser(self) -> None:
        from notif_parser import parse_notification

        mov, _ = parse_notification("Prexpe", "Recibiste S/ 1,250.50 de JUAN PEREZ", 1796700000000, "pe.prexpe.app")
        self.assertEqual((mov["amount"], mov["currency"], mov["direction"]), (1250.50, "PEN", "IN"))
        mov, _ = parse_notification("Prexpe", "Enviaste S/ 20.00 a MARIA", 1796700000000)
        self.assertEqual(mov["direction"], "OUT")
        mov, _ = parse_notification("Prexpe", "Te transfirieron US$ 15 desde el exterior", 1796700000000)
        self.assertEqual((mov["amount"], mov["currency"]), (15.0, "USD"))
        mov, _ = parse_notification("Prexpe", "Abono de 50,00 soles en tu cuenta", 1796700000000, provider="ligo")
        self.assertEqual((mov["amount"], mov["direction"], mov["source"]), (50.0, "IN", "android_ligo"))
        mov, _ = parse_notification("Yape!", "Juan Perez te envió un pago por S/ 35.00", 1796700000000, provider="yape")
        self.assertEqual((mov["amount"], mov["direction"], mov["source"]), (35.0, "IN", "android_yape"))
        # Sin monto / sin dirección: se ignoran con motivo
        self.assertIsNone(parse_notification("Prexpe", "Bienvenido a Prexpe", 1)[0])
        self.assertIsNone(parse_notification("Prexpe", "Tu saldo es S/ 30.00", 1)[0])
        # Re-publicación de la misma notificación dentro de 5 min => mismo hash
        a, _ = parse_notification("P", "Recibiste S/ 9.00", 1796700000000)
        b, _ = parse_notification("P", "Recibiste S/ 9.00", 1796700060000)
        self.assertEqual(a["tx_hash"], b["tx_hash"])

    def test_android_push_notification_endpoint(self) -> None:
        client = TestClient(app)
        path = "/api/integrations/push-notification"

        # Generar Token Móvil dedicado autenticado como admin
        client.post("/api/auth/login", json={"username": "admin", "password": "admin2027"})
        tok_res = client.post("/api/mobile-token/generate")
        self.assertEqual(tok_res.status_code, 200)
        mob_token = tok_res.json()["token"]
        self.assertTrue(mob_token.startswith("mob_prexpe_"))
        client.post("/api/auth/logout")

        def mob_post(payload: dict, tok: str | None = None):
            return client.post(
                path,
                json=payload,
                headers={"X-MOBILE-TOKEN": tok or mob_token},
            )

        # Prueba (dry_run): interpreta pero no guarda y registra ping de conexión
        dry = mob_post({"provider": "yape", "title": "Yape", "text": "Recibiste S/ 77.00", "dry_run": True})
        self.assertEqual(dry.status_code, 200)
        self.assertTrue(dry.json()["parsed"])
        self.assertFalse(dry.json()["saved"])
        self.assertTrue(bool(dry.json().get("tx_time")))
        self.assertEqual(storage.list_transactions(limit=10), [])

        client.post("/api/auth/login", json={"username": "admin", "password": "admin2027"})
        chk = client.get("/api/mobile-token/check")
        self.assertEqual(chk.status_code, 200)
        self.assertTrue(chk.json()["connected"])
        self.assertEqual(chk.json()["last_ping"]["provider"], "yape")
        client.post("/api/auth/logout")

        # Notificación real: se guarda una vez aunque se envíe dos veces
        n1 = mob_post({"title": "Prexpe", "text": "Recibiste S/ 77.00 de ANA", "posted_at_ms": 1796700000000})
        n2 = mob_post({"title": "Prexpe", "text": "Recibiste S/ 77.00 de ANA", "posted_at_ms": 1796700030000})
        self.assertEqual(n1.json()["inserted"], 1)
        self.assertEqual(n2.json()["inserted"], 0)
        self.assertEqual(len(storage.list_transactions(limit=10)), 1)

        # Auto-confirmación instantánea al llegar notificación para un pedido PENDING
        from verifier import create_payment_order
        pending_ord = create_payment_order(15.18, "PEN", customer_name="Luis")
        n3 = mob_post({"title": "Prexpe", "text": "Recibiste S/ 15.18 de LUIS", "posted_at_ms": 1796700090000})
        self.assertEqual(n3.status_code, 200)
        self.assertIn(pending_ord["order_id"], n3.json().get("auto_confirmed_orders", []))
        self.assertEqual(storage.get_order(pending_ord["order_id"])["status"], "ACCEPTED")

        # No es un pago: responde 200 con parsed=False (la app no reintenta)
        junk = mob_post({"title": "Prexpe", "text": "Nueva promoción disponible"})
        self.assertEqual(junk.status_code, 200)
        self.assertFalse(junk.json()["parsed"])

        # Token inválido o faltante => 401
        self.assertEqual(mob_post({"text": "Recibiste S/ 1.00"}, tok="mob_invalido").status_code, 401)
        self.assertEqual(client.post(path, json={"text": "Recibiste S/ 1.00"}).status_code, 401)

        # Verifica que get_setting también funcione cuando Supabase está activo
        with patch("storage.is_supabase_enabled", return_value=True), patch(
            "storage.sb_get_setting", return_value="mob_sb_123"
        ):
            self.assertEqual(storage.get_setting("mobile_ingest_token"), "mob_sb_123")

    def test_security_headers_and_unauthenticated_blocks(self) -> None:
        client = TestClient(app)
        # Rutas privadas deben rechazar acceso sin sesión del panel
        self.assertEqual(client.get("/api/keys/status").status_code, 401)
        self.assertEqual(client.get("/api/keys/reveal").status_code, 401)
        self.assertEqual(client.post("/api/keys/generate").status_code, 401)
        self.assertEqual(client.get("/api/integrations/gas").status_code, 401)
        self.assertEqual(
            client.post(
                "/api/auth/change-password",
                json={"current_password": "admin2027", "new_password": "OtraClave999"},
            ).status_code,
            401,
        )
        # Headers de seguridad presentes
        res = client.get("/api/health")
        self.assertEqual(res.headers.get("x-frame-options"), "DENY")
        self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(res.headers.get("cache-control"), "no-store")

