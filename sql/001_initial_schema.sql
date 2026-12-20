-- Blue Labs: Body Language — PostgreSQL + TimescaleDB + PostGIS Schema
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Runtime Tunables Meta Table
CREATE TABLE IF NOT EXISTS tunables (
    key VARCHAR(120) PRIMARY KEY,
    category VARCHAR(64) NOT NULL DEFAULT 'general',
    value JSONB NOT NULL,
    value_type VARCHAR(16) NOT NULL,
    description TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO tunables (key, category, value, value_type, description) VALUES
    ('ui.default_theme', 'ui', '"future-medicine"', 'string', 'Default OKLCH theme'),
    ('auth.session_rolling_ttl_days', 'security', '7', 'int', '7-day rolling Passkey/OTP session window'),
    ('keys.expiry_warning_days', 'security', '7', 'int', 'Days before key expiration to trigger avatar badge'),
    ('vision.local_ollama_url', 'ai', '"http://127.0.0.1:11434"', 'string', 'Local RTX 3090 Ollama endpoint'),
    ('vision.local_model_name', 'ai', '"qwen2.5vl:7b"', 'string', 'Local RTX 3090 Vision model')
ON CONFLICT (key) DO NOTHING;

-- 2. Multi-Tenant Users Table
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    display_name VARCHAR(120) NOT NULL,
    google_sub VARCHAR(255) UNIQUE,
    avatar_url TEXT,
    is_app_owner BOOLEAN NOT NULL DEFAULT FALSE,
    height_cm DOUBLE PRECISION,
    birth_date DATE,
    biological_sex VARCHAR(16),
    theme_name VARCHAR(32) NOT NULL DEFAULT 'future-medicine',
    color_scheme_mode VARCHAR(16) NOT NULL DEFAULT 'device',
    unit_glucose VARCHAR(16) NOT NULL DEFAULT 'mg/dL',
    unit_weight VARCHAR(16) NOT NULL DEFAULT 'lbs',
    unit_temp VARCHAR(8) NOT NULL DEFAULT 'F',
    unit_distance VARCHAR(8) NOT NULL DEFAULT 'mi',
    totp_secret_encrypted BYTEA,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed Default Operator Profile (David)
INSERT INTO users (id, email, display_name, is_app_owner, height_cm, birth_date, biological_sex)
VALUES ('00000000-0000-0000-0000-000000000001', 'david.ford@blue-labs.org', 'David', TRUE, 180.0, '1980-01-01', 'male')
ON CONFLICT (id) DO NOTHING;

-- 3. Family RBAC Profile Shares
CREATE TABLE IF NOT EXISTS profile_shares (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    viewer_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_user_id, viewer_user_id)
);

-- 4. Encrypted Credential Vault
CREATE TABLE IF NOT EXISTS vault_credentials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider VARCHAR(64) NOT NULL,
    key_label VARCHAR(120) NOT NULL,
    encrypted_payload BYTEA NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ,
    warn_days_before INTEGER NOT NULL DEFAULT 7,
    last_verified_at TIMESTAMPTZ,
    UNIQUE (user_id, provider, key_label)
);

-- 5. PostGIS 3D Geofence Polygons
CREATE TABLE IF NOT EXISTS geofences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label VARCHAR(120) NOT NULL,
    activity_hint VARCHAR(64),
    boundary GEOMETRY(POLYGONZ, 4326) NOT NULL,
    altitude_min_m DOUBLE PRECISION,
    altitude_max_m DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. TimescaleDB Hypertable: Glucose
CREATE TABLE IF NOT EXISTS telemetry_glucose (
    time TIMESTAMPTZ NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    value_mg_dl INTEGER NOT NULL,
    trend_arrow VARCHAR(16) NOT NULL,
    rate_of_change DOUBLE PRECISION,
    source VARCHAR(32) NOT NULL DEFAULT 'dexcom_g7',
    PRIMARY KEY (time, user_id)
);
SELECT create_hypertable('telemetry_glucose', 'time', if_not_exists => TRUE);

-- 7. TimescaleDB Hypertable: Watch 9 Vitals
CREATE TABLE IF NOT EXISTS telemetry_vitals (
    time TIMESTAMPTZ NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    metric_type VARCHAR(32) NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    unit VARCHAR(16) NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'galaxy_watch_9',
    PRIMARY KEY (time, user_id, metric_type)
);
SELECT create_hypertable('telemetry_vitals', 'time', if_not_exists => TRUE);

-- 8. TimescaleDB Hypertable: Ablegrid Scale BIA & Fitdays Comparison
CREATE TABLE IF NOT EXISTS telemetry_scale (
    time TIMESTAMPTZ NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    weight_kg DOUBLE PRECISION NOT NULL,
    impedance_ohms INTEGER,
    calc_body_fat_pct DOUBLE PRECISION,
    calc_muscle_mass_kg DOUBLE PRECISION,
    calc_water_pct DOUBLE PRECISION,
    calc_bone_mass_kg DOUBLE PRECISION,
    calc_visceral_fat DOUBLE PRECISION,
    calc_bmr_kcal INTEGER,
    fitdays_body_fat_pct DOUBLE PRECISION,
    fitdays_muscle_mass_kg DOUBLE PRECISION,
    fitdays_water_pct DOUBLE PRECISION,
    raw_ble_hex TEXT,
    PRIMARY KEY (time, user_id)
);
SELECT create_hypertable('telemetry_scale', 'time', if_not_exists => TRUE);

-- 9. TimescaleDB Hypertable: Context, Workstation Keyboard & Geofence Posture
CREATE TABLE IF NOT EXISTS telemetry_context (
    time TIMESTAMPTZ NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    location GEOMETRY(POINTZ, 4326),
    matched_geofence_id UUID REFERENCES geofences(id) ON DELETE SET NULL,
    posture_state VARCHAR(32) NOT NULL,
    keyboard_strokes_per_min INTEGER DEFAULT 0,
    source VARCHAR(32) NOT NULL,
    PRIMARY KEY (time, user_id)
);
SELECT create_hypertable('telemetry_context', 'time', if_not_exists => TRUE);

-- 10. AI Meal Vision & Portion Ratio Log
CREATE TABLE IF NOT EXISTS meals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    image_path TEXT,
    classification VARCHAR(24) NOT NULL,
    ai_model_used VARCHAR(64) NOT NULL,
    base_calories INTEGER NOT NULL,
    base_carbs_g DOUBLE PRECISION NOT NULL,
    base_protein_g DOUBLE PRECISION NOT NULL,
    base_fat_g DOUBLE PRECISION NOT NULL,
    consumed_ratio DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    items_breakdown JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT
);
