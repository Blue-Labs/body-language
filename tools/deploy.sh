#!/bin/bash
#
# deploy.sh - Sync local body-language to the live web container (`ct-web`)
#
# Automatically detects when dependencies, code, or Alembic migrations changed
# and takes the appropriate action:
#   1. Syncs code to `ct-web` at the same filesystem path
#   2. Installs Poetry dependencies if `poetry.lock` changed (or venv missing)
#   3. Applies pending Alembic migrations if the remote DB is behind `head`
#   4. Restarts `body-language.service` if code, dependencies, or migrations changed
#
# Usage:
#   ./tools/deploy.sh [options] [remote_host]
#   (Requires bash — use ./ or `bash tools/deploy.sh`; plain `sh` may be dash and fail on [[ ... ]].)
#
# Options:
#   -q, --quiet             Minimal output (for automated/background use)
#   -f, --force             Force install deps, check migrations, and restart service
#   -r, --restart           Force restart service after sync even if no code changed
#   -n, --no-restart        Sync, install deps, and migrate, but do not restart service
#   -m, --migrate           Apply pending Alembic migrations (default when behind head)
#   --no-migrate            Skip checking/applying Alembic migrations
#   --stamp-migrations      Mark DB as at head without running migration SQL
#   --no-bump               Do not auto-bump pyproject.toml version before syncing
#   -s, --setup             Run initial server setup (create directory & Poetry virtualenv)
#   -h, --help              Show this help message
#
# Examples:
#   ./tools/deploy.sh                        # Sync to ct-web, auto-migrate & auto-restart if needed
#   ./tools/deploy.sh -r                     # Sync and force restart body-language.service
#   ./tools/deploy.sh -f                     # Force full deploy (deps + migrate + restart)
#   ./tools/deploy.sh --stamp-migrations     # Stamp Alembic head on remote DB without executing SQL
#

set -euo pipefail

# Get script directory and project root
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

# Defaults
QUIET=false
FORCE=false
DO_RESTART=false
NO_RESTART=false
DO_SETUP=false
STAMP_MIGRATIONS=false
DO_MIGRATE=true
DO_BUMP=true
REMOTE_HOST="${REMOTE_HOST:-ct-web}"
REMOTE_PATH="${REMOTE_PATH:-$PROJECT_ROOT}"
SERVICE_NAME="${SERVICE_NAME:-body-language.service}"
SSH_IDENTITY_FILE="${SSH_IDENTITY_FILE:-${HOME}/.ssh/id_ecdsa_p521_ai_upkeep}"
SSH_CMD=(ssh -i "${SSH_IDENTITY_FILE}" -o IdentitiesOnly=yes)
RSYNC_RSH="ssh -i ${SSH_IDENTITY_FILE} -o IdentitiesOnly=yes"

# Ordered "label|relative/path.ini" entries for Alembic environments
ALEMBIC_ENVS=(
    "main|alembic.ini"
)

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        -q|--quiet)
            QUIET=true
            shift
            ;;
        -f|--force)
            FORCE=true
            shift
            ;;
        -r|--restart)
            DO_RESTART=true
            shift
            ;;
        -n|--no-restart)
            NO_RESTART=true
            shift
            ;;
        -s|--setup)
            DO_SETUP=true
            shift
            ;;
        --stamp-migrations)
            STAMP_MIGRATIONS=true
            shift
            ;;
        -m|--migrate)
            DO_MIGRATE=true
            shift
            ;;
        --no-migrate)
            DO_MIGRATE=false
            shift
            ;;
        --no-bump)
            DO_BUMP=false
            shift
            ;;
        -h|--help)
            head -n 34 "$0" | tail -n +3
            exit 0
            ;;
        -*)
            echo "Unknown option: $1"
            exit 1
            ;;
        *)
            REMOTE_HOST="$1"
            shift
            ;;
    esac
done

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() {
    $QUIET || echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    $QUIET || echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1" >&2
}

log_status() {
    echo -e "${BLUE}[DEPLOY]${NC} $1"
}

if ! $DO_MIGRATE && $STAMP_MIGRATIONS; then
    log_error "Cannot combine --no-migrate and --stamp-migrations."
    exit 1
fi

# Temp file for command output
SYNC_LOG="/tmp/body-language-deploy-sync-$$.log"

# Test SSH connection
log_info "Connecting to ${REMOTE_HOST}..."
if ! "${SSH_CMD[@]}" -o ConnectTimeout=5 -o BatchMode=yes "${REMOTE_HOST}" "echo ok" > /dev/null 2>&1; then
    log_error "Cannot connect to ${REMOTE_HOST}"
    exit 1
fi

# Ensure remote target directory exists
"${SSH_CMD[@]}" "${REMOTE_HOST}" "mkdir -p '${REMOTE_PATH}'"

#
# Initial server setup (optional -s)
#
if $DO_SETUP; then
    log_status "Running initial server setup on ${REMOTE_HOST}:${REMOTE_PATH}..."
    "${SSH_CMD[@]}" "${REMOTE_HOST}" "
set -e
mkdir -p '${REMOTE_PATH}'
if ! command -v poetry &> /dev/null; then
    echo '[SETUP] ERROR: Poetry not found on ${REMOTE_HOST}.'
    exit 1
fi
echo '[SETUP] Remote directory and Poetry verified.'
"
    FORCE=true
    DO_RESTART=true
fi

#
# 1. Auto-bump canonical version in pyproject.toml & sync files to remote host
#
if $DO_BUMP; then
    BUMPED_VERSION=$(python3 "${PROJECT_ROOT}/tools/sync_version.py" --bump)
    log_status "Bumped version in pyproject.toml -> v${BUMPED_VERSION}"
else
    BUMPED_VERSION=$(python3 "${PROJECT_ROOT}/tools/sync_version.py")
    log_info "Using current version in pyproject.toml: v${BUMPED_VERSION} (--no-bump)"
fi

log_info "Syncing to ${REMOTE_HOST}:${REMOTE_PATH}"

LOCAL_LOCK_HASH=$(md5sum "${PROJECT_ROOT}/poetry.lock" 2>/dev/null | cut -d' ' -f1) || LOCAL_LOCK_HASH="none"
REMOTE_LOCK_HASH=$("${SSH_CMD[@]}" -o ConnectTimeout=5 "${REMOTE_HOST}" \
    "cat '${REMOTE_PATH}/.pytest_cache/.deployed_lock_hash' 2>/dev/null || md5sum '${REMOTE_PATH}/poetry.lock' 2>/dev/null | cut -d' ' -f1" 2>/dev/null) || REMOTE_LOCK_HASH="none"

RSYNC_OUTPUT=$(rsync -avz -e "${RSYNC_RSH}" --delete --itemize-changes \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='*.pyo' \
    --exclude='.mypy_cache' \
    --exclude='.pytest_cache' \
    --exclude='.ruff_cache' \
    --exclude='.coverage' \
    --exclude='.git' \
    --exclude='.env' \
    --exclude='client_secret*.json' \
    --exclude='.venv/' \
    --exclude='venv/' \
    --exclude='*.egg-info/' \
    --exclude='.DS_Store' \
    --exclude='android/.gradle/' \
    --exclude='android/build/' \
    --exclude='android/app/build/' \
    --exclude='android/local.properties' \
    "${PROJECT_ROOT}/" \
    "${REMOTE_HOST}:${REMOTE_PATH}/" 2>&1) || {
        log_error "rsync failed (exit $?)"
        echo "$RSYNC_OUTPUT" | tail -20
        log_error "Full log: $SYNC_LOG"
        echo "$RSYNC_OUTPUT" >> "$SYNC_LOG"
        exit 1
    }

echo "$RSYNC_OUTPUT" > "$SYNC_LOG"

CHANGED_COUNT=$(echo "$RSYNC_OUTPUT" | (grep -E '^[<>ch]' || true) | wc -l | tr -d ' ')

#
# Analyze what changed
#
DEPS_CHANGED=false
CODE_CHANGED=false
VENV_MISSING=false

REMOTE_VENV_PATH=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry env info --path 2>/dev/null || true")
if [[ -z "$REMOTE_VENV_PATH" ]]; then
    VENV_MISSING=true
    DEPS_CHANGED=true
    log_info "No Poetry virtualenv found on ${REMOTE_HOST}; will install dependencies"
elif ! "${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry run alembic --version >/dev/null 2>&1"; then
    DEPS_CHANGED=true
    log_info "Alembic missing in remote Poetry virtualenv; will install dependencies"
fi

if $FORCE; then
    DEPS_CHANGED=true
    CODE_CHANGED=true
    DO_RESTART=true
else
    if [[ "$LOCAL_LOCK_HASH" != "$REMOTE_LOCK_HASH" ]]; then
        DEPS_CHANGED=true
        log_info "poetry.lock changed (local: ${LOCAL_LOCK_HASH:0:8}... remote: ${REMOTE_LOCK_HASH:0:8}...)"
    fi

    # Detect changes to runtime files (Python, Jinja2 templates, static JS/CSS, pyproject.toml, alembic)
    if echo "$RSYNC_OUTPUT" | grep -qE '^[<>ch*].*(src/|alembic/|pyproject\.toml|alembic\.ini)'; then
        CODE_CHANGED=true
        log_info "Application/runtime files changed"
    fi
fi

if [[ "$CHANGED_COUNT" -gt 0 ]]; then
    log_status "Synced ${CHANGED_COUNT} item(s) to ${REMOTE_HOST}:${REMOTE_PATH}"
else
    log_status "No file changes from rsync"
fi

#
# Install Poetry dependencies if needed
#
if $DEPS_CHANGED; then
    log_status "Installing Poetry dependencies on ${REMOTE_HOST}..."
    if "${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry install --only main && mkdir -p .pytest_cache && md5sum poetry.lock | cut -d' ' -f1 > .pytest_cache/.deployed_lock_hash" >> "$SYNC_LOG" 2>&1; then
        log_info "Dependencies installed"
    else
        log_error "Failed to install dependencies (see $SYNC_LOG)"
        tail -n 25 "$SYNC_LOG" >&2
        exit 1
    fi
fi

#
# 2. Check and apply Alembic migrations if appropriate
#
MIGRATIONS_APPLIED=false
PENDING_MIGRATIONS=false
MULTIPLE_ALEMBIC_HEADS=false
PENDING_ENV_ENTRIES=()

if $DO_MIGRATE || $STAMP_MIGRATIONS; then
    for _ale_entry in "${ALEMBIC_ENVS[@]}"; do
        _ale_label="${_ale_entry%%|*}"
        _ale_ini="${_ale_entry#*|}"
        _remote_ini=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "test -f '${REMOTE_PATH}/${_ale_ini}' && echo yes || echo no" 2>/dev/null || echo "no")
        if [[ "$_remote_ini" != "yes" ]]; then
            log_info "Alembic [${_ale_label}]: skip (no ${_ale_ini} on server)"
            continue
        fi

        if ! _heads_raw=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry run alembic -c '${_ale_ini}' heads" 2>> "$SYNC_LOG"); then
            log_error "Alembic [${_ale_label}]: failed to query heads for ${_ale_ini} (see $SYNC_LOG)"
            tail -n 20 "$SYNC_LOG" >&2
            exit 1
        fi
        if ! _current_raw=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry run alembic -c '${_ale_ini}' current" 2>> "$SYNC_LOG"); then
            log_error "Alembic [${_ale_label}]: failed to query current revision for ${_ale_ini} (see $SYNC_LOG)"
            tail -n 20 "$SYNC_LOG" >&2
            exit 1
        fi
        _current_rev=$(echo "$_current_raw" | awk 'NF {print $1; exit}' | tr -d '\r' || true)
        _head_count=$(echo "$_heads_raw" | awk 'NF' | wc -l | tr -d ' ')
        _head_rev=$(echo "$_heads_raw" | awk 'NF {print $1; exit}' | tr -d '\r' || true)

        if [[ -z "$_head_rev" ]]; then
            log_error "Alembic [${_ale_label}]: no head revision found for ${_ale_ini}"
            exit 1
        elif [[ "${_head_count:-0}" -gt 1 ]]; then
            MULTIPLE_ALEMBIC_HEADS=true
            PENDING_MIGRATIONS=true
            log_error "Alembic [${_ale_label}]: ${_head_count} heads detected in ${_ale_ini} — merge required before migrating."
        elif [[ -z "$_current_rev" && -n "$_head_rev" ]]; then
            PENDING_MIGRATIONS=true
            PENDING_ENV_ENTRIES+=("$_ale_entry")
            log_info "Alembic [${_ale_label}]: database at (none) -> head (${_head_rev})"
        elif [[ -n "$_current_rev" && -n "$_head_rev" && "$_current_rev" != "$_head_rev" ]]; then
            PENDING_MIGRATIONS=true
            PENDING_ENV_ENTRIES+=("$_ale_entry")
            log_info "Alembic [${_ale_label}]: database at ${_current_rev} -> head (${_head_rev})"
        else
            log_info "Alembic [${_ale_label}]: up to date (${_current_rev})"
        fi
    done

    if $MULTIPLE_ALEMBIC_HEADS; then
        exit 1
    fi

    if $STAMP_MIGRATIONS; then
        for _entry in "${ALEMBIC_ENVS[@]}"; do
            _label="${_entry%%|*}"
            _ini="${_entry#*|}"
            log_status "Alembic [${_label}]: stamping head (${_ini})..."
            if ! "${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry run alembic -c '${_ini}' stamp head" >> "$SYNC_LOG" 2>&1; then
                log_error "alembic stamp head failed for ${_ini} (see $SYNC_LOG)"
                tail -n 20 "$SYNC_LOG" >&2
                exit 1
            fi
            log_info "Alembic [${_label}]: stamped at head"
        done
    elif $PENDING_MIGRATIONS && $DO_MIGRATE; then
        for _entry in "${PENDING_ENV_ENTRIES[@]}"; do
            _label="${_entry%%|*}"
            _ini="${_entry#*|}"
            log_status "Alembic [${_label}]: applying migrations (poetry run alembic -c ${_ini} upgrade head)..."
            if ! "${SSH_CMD[@]}" "${REMOTE_HOST}" "cd '${REMOTE_PATH}' && poetry run alembic -c '${_ini}' upgrade head" >> "$SYNC_LOG" 2>&1; then
                log_error "alembic upgrade head failed for ${_ini} (see $SYNC_LOG)"
                tail -n 20 "$SYNC_LOG" >&2
                exit 1
            fi
            MIGRATIONS_APPLIED=true
            log_info "Alembic [${_label}]: migrations applied"
        done
    fi
fi

#
# 3. Restart systemd service if appropriate
#
SHOULD_RESTART=false
if ! $NO_RESTART; then
    if $DO_RESTART || $CODE_CHANGED || $DEPS_CHANGED || $MIGRATIONS_APPLIED; then
        SHOULD_RESTART=true
    fi
fi

if $SHOULD_RESTART; then
    SERVICE_EXISTS=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "systemctl list-unit-files '${SERVICE_NAME}' 2>/dev/null | grep -c '${SERVICE_NAME%.service}'" || true)
    if [[ "${SERVICE_EXISTS:-0}" -eq 0 ]]; then
        log_warn "Systemd unit ${SERVICE_NAME} not found on ${REMOTE_HOST}; skipping restart."
    else
        log_status "Restarting ${SERVICE_NAME} on ${REMOTE_HOST}..."
        # Passwordless restart needs this exact command in
        # /etc/sudoers.d/body-language (NOPASSWD). Fall back to a TTY prompt if that rule is absent.
        if "${SSH_CMD[@]}" "${REMOTE_HOST}" "sudo -n systemctl restart '${SERVICE_NAME}'" >> "$SYNC_LOG" 2>&1 \
            || "${SSH_CMD[@]}" -t "${REMOTE_HOST}" "sudo systemctl restart '${SERVICE_NAME}'" 2>> "$SYNC_LOG"; then
            sleep 1
            if "${SSH_CMD[@]}" "${REMOTE_HOST}" "systemctl is-active --quiet '${SERVICE_NAME}'"; then
                log_status "${SERVICE_NAME} is active and running"
                HEALTH_JSON=$("${SSH_CMD[@]}" "${REMOTE_HOST}" "curl -fsS --max-time 5 http://127.0.0.1:7996/api/v1/health 2>/dev/null || true")
                if [[ -n "$HEALTH_JSON" ]]; then
                    log_info "Health check: ${HEALTH_JSON}"
                fi
            else
                log_error "${SERVICE_NAME} failed to stay active! Check logs with:"
                log_error "  ssh ${REMOTE_HOST} 'journalctl -u ${SERVICE_NAME} -n 50 --no-pager'"
                exit 1
            fi
        else
            log_error "Failed to restart ${SERVICE_NAME}"
            exit 1
        fi
    fi
elif $NO_RESTART; then
    log_info "Skipping service restart (--no-restart specified)"
else
    log_info "No runtime, dependency, or migration changes; service restart not needed (use -r to force)"
fi

$QUIET || echo ""
log_status "Deploy complete"
