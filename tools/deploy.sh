#!/bin/bash
#
# deploy.sh - Sync local body-language to the live web container (`ct-web`)
#
# Automatically detects when dependencies, code, or Alembic migrations changed
# and takes the appropriate action:
#   1. Syncs code to `ct-web` via restricted `rrsync` (`--rsync-path=rsync-body-language`)
#   2. Installs Poetry dependencies if `poetry.lock` changed (or venv missing)
#   3. Applies pending Alembic migrations if the remote DB is behind `head`
#   4. Restarts `body-language.service` if code, dependencies, or migrations changed
#
# Uses `~/.ssh/id_ecdsa_p521_bluelabs_www` exclusively (`-F /dev/null`,
# `IdentityAgent=none`, `BatchMode=yes`) so personal keys / pinentry are never invoked.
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
SERVICE_NAME="${SERVICE_NAME:-body-language.service}"
SSH_IDENTITY_FILE="${SSH_IDENTITY_FILE:-${HOME}/.ssh/id_ecdsa_p521_bluelabs_www}"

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
            head -n 37 "$0" | tail -n +3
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

# Resolve HostName, Port, and User for REMOTE_HOST from ~/.ssh/config once,
# then pass -F /dev/null + IdentityAgent=none + BatchMode=yes so OpenSSH
# strictly uses SSH_IDENTITY_FILE and never falls back to personal keys or pinentry.
SSH_CFG=$(ssh -G "${REMOTE_HOST}" 2>/dev/null || true)
SSH_HOSTNAME=$(awk '$1=="hostname" {print $2; exit}' <<< "$SSH_CFG")
SSH_PORT=$(awk '$1=="port" {print $2; exit}' <<< "$SSH_CFG")
SSH_USER=$(awk '$1=="user" {print $2; exit}' <<< "$SSH_CFG")
SSH_HOSTNAME="${SSH_HOSTNAME:-$REMOTE_HOST}"
SSH_PORT="${SSH_PORT:-6922}"
SSH_USER="${SSH_USER:-$USER}"
SSH_TARGET="${SSH_USER}@${SSH_HOSTNAME}"

SSH_OPTS=(
    -F /dev/null
    -i "${SSH_IDENTITY_FILE}"
    -o IdentitiesOnly=yes
    -o IdentityAgent=none
    -o BatchMode=yes
    -o StrictHostKeyChecking=accept-new
    -o UserKnownHostsFile="${HOME}/.ssh/known_hosts"
    -p "${SSH_PORT}"
)
SSH_CMD=(ssh "${SSH_OPTS[@]}" "${SSH_TARGET}")
RSYNC_RSH="ssh -F /dev/null -i '${SSH_IDENTITY_FILE}' -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile='${HOME}/.ssh/known_hosts' -p '${SSH_PORT}'"

# Temp file for command output
SYNC_LOG="/tmp/body-language-deploy-sync-$$.log"

# Test SSH connection strictly with the dedicated deploy key
if [[ ! -f "${SSH_IDENTITY_FILE}" ]]; then
    log_error "SSH identity file not found: ${SSH_IDENTITY_FILE}"
    exit 1
fi
log_info "Connecting to ${REMOTE_HOST} (${SSH_TARGET}:${SSH_PORT}) with ${SSH_IDENTITY_FILE}..."
if ! ssh "${SSH_OPTS[@]}" -o ConnectTimeout=5 "${SSH_TARGET}" "deploy body-language ping" > /dev/null 2>&1; then
    log_error "Cannot connect to ${REMOTE_HOST} using ${SSH_IDENTITY_FILE}"
    exit 1
fi

#
# Initial server setup (optional -s)
#
if $DO_SETUP; then
    log_status "Running initial server setup on ${REMOTE_HOST}..."
    "${SSH_CMD[@]}" "deploy body-language setup"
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

log_info "Syncing to ${REMOTE_HOST} (body-language)"

LOCAL_LOCK_HASH=$(md5sum "${PROJECT_ROOT}/poetry.lock" 2>/dev/null | cut -d' ' -f1) || LOCAL_LOCK_HASH="none"
REMOTE_LOCK_HASH=$("${SSH_CMD[@]}" "deploy body-language lock-hash" 2>/dev/null) || REMOTE_LOCK_HASH="none"
REMOTE_LOCK_HASH="${REMOTE_LOCK_HASH:-none}"

RSYNC_OUTPUT=$(rsync -avz -e "${RSYNC_RSH}" \
    --rsync-path="rsync-body-language" \
    --delete --itemize-changes \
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
    "${SSH_TARGET}:." 2>&1) || {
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

VENV_STATUS=$("${SSH_CMD[@]}" "deploy body-language venv-check" 2>/dev/null || echo "missing-venv")
if [[ "$VENV_STATUS" == "missing-venv" ]]; then
    DEPS_CHANGED=true
    log_info "No Poetry virtualenv found on ${REMOTE_HOST}; will install dependencies"
elif [[ "$VENV_STATUS" == "missing-alembic" ]]; then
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
    if grep -E '^[<>ch*].*(src/|alembic/|pyproject\.toml|alembic\.ini)' <<< "$RSYNC_OUTPUT" >/dev/null; then
        CODE_CHANGED=true
        log_info "Application/runtime files changed"
    fi
fi

if [[ "$CHANGED_COUNT" -gt 0 ]]; then
    log_status "Synced ${CHANGED_COUNT} item(s) to ${REMOTE_HOST}"
else
    log_status "No file changes from rsync"
fi

#
# Install Poetry dependencies if needed
#
if $DEPS_CHANGED; then
    log_status "Installing Poetry dependencies on ${REMOTE_HOST}..."
    if "${SSH_CMD[@]}" "deploy body-language install-deps" >> "$SYNC_LOG" 2>&1; then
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

if $DO_MIGRATE || $STAMP_MIGRATIONS; then
    if ! _heads_raw=$("${SSH_CMD[@]}" "deploy body-language alembic-heads" 2>> "$SYNC_LOG"); then
        log_error "Alembic [main]: failed to query heads (see $SYNC_LOG)"
        tail -n 20 "$SYNC_LOG" >&2
        exit 1
    fi
    if ! _current_raw=$("${SSH_CMD[@]}" "deploy body-language alembic-current" 2>> "$SYNC_LOG"); then
        log_error "Alembic [main]: failed to query current revision (see $SYNC_LOG)"
        tail -n 20 "$SYNC_LOG" >&2
        exit 1
    fi
    _current_rev=$(echo "$_current_raw" | awk 'NF {print $1; exit}' | tr -d '\r' || true)
    _head_count=$(echo "$_heads_raw" | awk 'NF' | wc -l | tr -d ' ')
    _head_rev=$(echo "$_heads_raw" | awk 'NF {print $1; exit}' | tr -d '\r' || true)

    if [[ -z "$_head_rev" ]]; then
        log_error "Alembic [main]: no head revision found"
        exit 1
    elif [[ "${_head_count:-0}" -gt 1 ]]; then
        MULTIPLE_ALEMBIC_HEADS=true
        PENDING_MIGRATIONS=true
        log_error "Alembic [main]: ${_head_count} heads detected — merge required before migrating."
    elif [[ -z "$_current_rev" && -n "$_head_rev" ]]; then
        PENDING_MIGRATIONS=true
        log_info "Alembic [main]: database at (none) -> head (${_head_rev})"
    elif [[ -n "$_current_rev" && -n "$_head_rev" && "$_current_rev" != "$_head_rev" ]]; then
        PENDING_MIGRATIONS=true
        log_info "Alembic [main]: database at ${_current_rev} -> head (${_head_rev})"
    else
        log_info "Alembic [main]: up to date (${_current_rev})"
    fi

    if $MULTIPLE_ALEMBIC_HEADS; then
        exit 1
    fi

    if $STAMP_MIGRATIONS; then
        log_status "Alembic [main]: stamping head..."
        if ! "${SSH_CMD[@]}" "deploy body-language alembic-stamp" >> "$SYNC_LOG" 2>&1; then
            log_error "alembic stamp head failed (see $SYNC_LOG)"
            tail -n 20 "$SYNC_LOG" >&2
            exit 1
        fi
        log_info "Alembic [main]: stamped at head"
    elif $PENDING_MIGRATIONS && $DO_MIGRATE; then
        log_status "Alembic [main]: applying migrations (alembic upgrade head)..."
        if ! "${SSH_CMD[@]}" "deploy body-language alembic-upgrade" >> "$SYNC_LOG" 2>&1; then
            log_error "alembic upgrade head failed (see $SYNC_LOG)"
            tail -n 20 "$SYNC_LOG" >&2
            exit 1
        fi
        MIGRATIONS_APPLIED=true
        log_info "Alembic [main]: migrations applied"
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
    SERVICE_EXISTS=$("${SSH_CMD[@]}" "deploy body-language service-exists" || true)
    if [[ "${SERVICE_EXISTS:-0}" -eq 0 ]]; then
        log_warn "Systemd unit ${SERVICE_NAME} not found on ${REMOTE_HOST}; skipping restart."
    else
        log_status "Restarting ${SERVICE_NAME} on ${REMOTE_HOST}..."
        if "${SSH_CMD[@]}" "deploy body-language restart" >> "$SYNC_LOG" 2>&1; then
            sleep 1
            if "${SSH_CMD[@]}" "deploy body-language status"; then
                log_status "${SERVICE_NAME} is active and running"
                HEALTH_JSON=$("${SSH_CMD[@]}" "deploy body-language health" 2>/dev/null || true)
                if [[ -n "$HEALTH_JSON" ]]; then
                    log_info "Health check: ${HEALTH_JSON}"
                fi
            else
                log_error "${SERVICE_NAME} failed to stay active! Check logs on ${REMOTE_HOST}."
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
