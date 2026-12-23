# Project Context: Blue Labs — Body Language (v0.5.0)

## 1. Architecture & Environment
- **Stack**: Python 3.14+, Poetry, FastAPI/Starlette, SQLAlchemy 2.0 (`AsyncSession` + `asyncpg`), PostgreSQL 18 + TimescaleDB + PostGIS + pgcrypto, Vanilla JS + Three.js frontend, Jinja2 templates, OKLCH CSS themes (`future-medicine`, `black-cat`, `forestry`).
- **Development & Deployment Workflow (Local → Staging on `ct-web`)**:
  - Code is authored on this local machine and then deployed to the Proxmox web container `ct-web` (`10.0.0.212`), which hosts `https://bodylanguage.blue-labs.org`, via `./tools/deploy.sh` (syncs to the same filesystem path on `ct-web`, installs Poetry deps if `poetry.lock` changed, runs `poetry run alembic upgrade head` if pending migrations exist, and restarts `body-language.service` if code/deps/migrations changed). SSH uses `~/.ssh/id_ecdsa_p521_bluelabs_www`. PostgreSQL lives on `ct-psql` (`10.0.0.211`).
  - **Local Review & Debugging**: You can spin up the project locally over HTTP (`poetry run body-language` / `poetry run python -m body_language.main` / `poetry run python bodylanguage`) and run unit tests via `poetry run pytest -v`.
  - **Secure Protocol Constraints**: Features requiring a secure HTTPS origin or production domain (TLS 1.3 ECDSA, HTTP/2, WebAuthn Passkeys for `rp_id="bodylanguage.blue-labs.org"`, `Secure` HTTPOnly cookies, etc.) must be deployed to `ct-web` first to be verified end-to-end.
- **Deployment (Live on `ct-web`)**:
  - Public URL: `https://bodylanguage.blue-labs.org` (TLS 1.3 ECDSA, HTTP/2, Nginx reverse proxy with `proxy_buffering off;` on `/ws/`).
  - Local Upstream: `127.0.0.1:7996` managed by `systemd` (`body-language.service`), configured via `.env` (`BLUELABS_DATABASE_URL`, `BLUELABS_MASTER_KEY`, `BLUELABS_HOST="127.0.0.1"`, `BLUELABS_PORT="7996"`).
  - Default Operator Profile: `David` (`david.ford@blue-labs.org`, UUID `00000000-0000-0000-0000-000000000001`).

## 2. Strict Coding & Architectural Rules
1. **Top-of-File Imports Only**: NEVER place `import` or `from ... import` statements inside functions, methods, or classes. All imports must be at the top of the module (enforced by AST test in `tests/test_phase5_persistence_snapshot_purge.py`).
2. **UTC Everywhere**: All `datetime` objects and Pydantic models (`UTCModel` in `core/crypto.py`) must be timezone-aware UTC (`TIMESTAMPTZ` in PostgreSQL).
3. **Non-Blocking WebSocket Fanout**: `ConnectionHub.broadcast_to_profile` (`core/websocket_bus.py`) uses `asyncio.gather` with a 1.5s timeout (`asyncio.wait_for`). All DOM updates target `[data-telemetry-id="..."]` attributes surgically via `web/static/js/bus.js` and update the Three.js digital twin (`three_twin.js`) on the same frame.
4. **Stateful HUD Snapshot & Graceful Test Fallback**: `TelemetryRepository` (`db/repository.py`) persists to PostgreSQL/TimescaleDB when connected (`db_connected: true`) and updates `self.snapshot` (`DashboardSnapshot`) so `GET /` renders the latest telemetry across page reloads. Unit tests must pass via `poetry run pytest` even without a live DB connection.
5. **Database Migrations via Alembic**: Do NOT modify `sql/001_initial_schema.sql` (it is already applied in production/staging on `ct-psql`). All new schema changes and `tunables` seeds must be authored as Alembic migrations under `alembic/versions/` and applied via `poetry run alembic upgrade head`. Because `asyncpg` uses prepared statements, always execute one SQL statement per `op.execute(...)` call (never combine multiple `;`-separated statements in a single `op.execute()`).
6. **Single-Source-of-Truth Version Sync (`pyproject.toml` → `__version__` → `tunables`)**:
   - `pyproject.toml` (`[project] version`) is the canonical source of truth.
   - `src/body_language/__init__.py` dynamically reads `pyproject.toml` via stdlib `tomllib`.
   - `./tools/deploy.sh` automatically increments the patch version in `pyproject.toml` via `tools/sync_version.py --bump` before syncing to `ct-web` (use `--no-bump` to skip).
   - On FastAPI startup (`sync_tunables_with_db`), `app.version` is upserted into PostgreSQL `tunables`, which fires the `trg_tunables_notify` trigger (`LISTEN tunables_updated`) and signals connected WebSocket HUD clients (`app_version_changed`) to preserve pending inputs and gracefully reload.

## 3. Current Status (Phase 5 Complete)
- All Phase 1–5 unit tests pass (`poetry run pytest -v`).
- PostgreSQL schema `sql/001_initial_schema.sql` is applied and live (`tunables`, `users`, `profile_shares`, `vault_credentials`, `geofences`, and TimescaleDB hypertables `telemetry_glucose`, `telemetry_vitals`, `telemetry_scale`, `telemetry_context`, plus `meals`).
- Test data purge endpoint (`POST /api/v1/admin/purge-test-data`) is live and verified.

## 4. Immediate Next Tasks
1. **UI Adjustment in `src/body_language/web/templates/dashboard.html.j2` (Completed)**:
   - Moved `Context: <strong data-telemetry-id="context-posture-current">...</strong>` out of the Ablegrid Scale card and into the **Galaxy Watch 9 // Vitals** card subtitle (next to `SpO2` and `Steps`).
   - Added `BMR: <strong data-telemetry-id="scale-bmr-current">...</strong>` to the Ablegrid Scale card subtitle alongside `Body Fat %`, and wired `scale-bmr-current` into `DashboardSnapshot`, `TelemetryRepository`, and `/api/v1/ingest/scale-ble`.
2. **Phase 6 — Real Hardware Daemons & Auth Lockdown**:
   - **Ablegrid `FI2016LB` BLE Scale Scanner (`ingestion/scale_ble_daemon.py`) (Completed)**: `AblegridScaleScannerDaemon` runs in FastAPI lifespan using `BleakScanner` with stabilized weigh-in lock, impedance upgrade within the 30s debounce window, BlueZ split `manufacturer_data` reconstruction, hot-reloadable `ble.scale_*` tunables, and `GET /api/v1/ingest/scale-ble/status`.
   - **Context Inference from Watch 9 / S26 Ultra (No Keyboard Daemon)**: Do NOT build or require a workstation keyboard monitoring daemon across computers. Context (`FAT_ASS_IN_CHAIR` when sedentary/0 steps vs `ACTIVE_WALKING`, `EXERCISING`, `MOWING_LAWN`, `DRIVING`) is inferred from Galaxy Watch 9 / S26 Ultra telemetry (steps, heart rate, activity state, and GPS geofences).
   - Wire live background task for Dexcom G7 (`ingestion/dexcom_poller.py`).
   - Wire Google OAuth2 + WebAuthn Passkeys + TOTP session enforcement middleware.
