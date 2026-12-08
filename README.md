# Verificador de Pagos Prexpe

Panel web + API para validar pagos de Prexpe. Los pagos llegan desde la **app Android** (`android_app/`), que lee las notificaciones de Prexpe del celular y las envía al panel.

## Piezas
- **Panel / API** (`app.py`, FastAPI): se despliega en Vercel. Login con PBKDF2, pedidos de 10 min (`/api/orders/...`), verificación (`/api/verify`), API Key + Secret con firma HMAC-SHA256.
- **App Android** (`android_app/`): escucha notificaciones de Prexpe y las envía a `POST /api/integrations/push-notification`. El APK se compila con GitHub Actions (`Build Android APK`) y se publica en *Releases* como `prexpe-sync.apk`.
- **Supabase**: tablas `bot_verif_*` (ejecutar `supabase_schema.sql`). Un workflow mantiene el proyecto activo (`keep_supabase_alive.yml`).
- **Google Apps Script** (`google_apps_script/Code.gs`): copia transacciones y pedidos a Google Sheets; se conecta desde el panel.
- **Worker con navegador** (`browser_session.py`, `Dockerfile`, `railway.toml`, `run.bat`): opcional, lee Prexpe con Playwright en una PC/servidor.

## Variables de entorno (Vercel / `.env`)
`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `PREXPE_API_KEY`, `PREXPE_API_SECRET`, `PANEL_SESSION_SECRET`, `GOOGLE_APPS_SCRIPT_URL` y `GOOGLE_APPS_SCRIPT_TOKEN` (opcionales).

## Firma de la API (HMAC)
Headers: `X-API-KEY`, `X-TIMESTAMP` (ms), `X-SIGNATURE = HMAC_SHA256(secret, timestamp + METHOD + path + body)`.

## Pruebas
`python -m unittest test_verificador.py -v`
