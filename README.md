# Verificador Automático de Pagos — Prexpe

Sistema local en Python (FastAPI + Playwright) para mantener una sesión persistente en `https://app.prexpe.com.pe/`, extraer transacciones entrantes con su fecha/monto y validar pagos automáticamente vía panel web o API.

## Seguridad y Privacidad
- **Sin contraseñas en texto plano:** No necesitas escribir ni guardar tu DNI/contraseña en archivos ni en el chat.
- **Inicio de sesión manual único:** Al presionar **Abrir Prexpe / Iniciar Sesión**, se abre Chromium con un perfil persistente local (`browser_profile/`). Tú inicias sesión manualmente (incluyendo reCAPTCHA o validación si Prexpe la solicita).
- **Sesión siempre activa:** El sistema nunca hace clic en "Cerrar sesión" ni borra cookies; mantiene un *keep-alive* periódico y sincroniza los movimientos automáticamente.
- **Encriptación local (DPAPI):** `security.py` incluye cifrado nativo de Windows DPAPI vinculado a tu usuario de Windows por si deseas almacenar tokens o secretos locales.

## Inicio rápido
1. Ejecuta `run.bat` (o `python app.py`).
2. Se abrirá el panel en `http://127.0.0.1:8765`.
3. Haz clic en **Abrir Prexpe / Iniciar Sesión** e ingresa a tu cuenta en la ventana de Chromium.
4. Una vez dentro de tu cuenta, haz clic en **Sincronizar Ahora** (luego se sincronizará automáticamente cada 60 segundos).

## Uso de la API (`POST /api/verify`)
```json
{
  "expected_amount": 50.00,
  "currency": "PEN",
  "order_id": "PED-1045",
  "date_from": "2026-12-07",
  "date_to": "2026-12-07"
}
```
Si `order_id` se envía, la transacción encontrada queda marcada como usada para evitar validar dos pedidos con el mismo abono.
