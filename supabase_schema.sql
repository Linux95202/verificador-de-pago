-- Ejecutar en el SQL Editor de Supabase (prefijo bot_verif_ para aislarlo de otros proyectos)
CREATE TABLE IF NOT EXISTS public.bot_verif_transactions (
    id BIGSERIAL PRIMARY KEY,
    tx_hash TEXT NOT NULL UNIQUE,
    tx_date DATE NOT NULL,
    tx_datetime_raw TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    amount NUMERIC(12, 2) NOT NULL,
    currency TEXT NOT NULL DEFAULT 'PEN',
    direction TEXT NOT NULL DEFAULT 'IN',
    raw_text TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'dom',
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verified_for_order TEXT DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_bot_verif_tx_lookup
    ON public.bot_verif_transactions (direction, currency, amount, tx_date);

CREATE TABLE IF NOT EXISTS public.bot_verif_verifications (
    id BIGSERIAL PRIMARY KEY,
    order_id TEXT DEFAULT NULL,
    expected_amount NUMERIC(12, 2) NOT NULL,
    currency TEXT NOT NULL DEFAULT 'PEN',
    date_from DATE DEFAULT NULL,
    date_to DATE DEFAULT NULL,
    reference_text TEXT DEFAULT NULL,
    status TEXT NOT NULL,
    matched_tx_hash TEXT DEFAULT NULL,
    notes TEXT NOT NULL DEFAULT '',
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.bot_verif_orders (
    id BIGSERIAL PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE,
    amount NUMERIC(12, 2) NOT NULL,
    currency TEXT NOT NULL DEFAULT 'PEN',
    customer_name TEXT NOT NULL DEFAULT '',
    callback_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PENDING',
    matched_tx_hash TEXT DEFAULT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.bot_verif_panel_users (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.bot_verif_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.bot_verif_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bot_verif_verifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bot_verif_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bot_verif_panel_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bot_verif_settings ENABLE ROW LEVEL SECURITY;
