"""Personal access token generation, hashing, and scope checks."""

import hashlib
import secrets

PAT_PREFIX = "blpat_"
GLUCOSE_READ_SCOPE = "glucose:read"
INGEST_WRITE_SCOPE = "ingest:write"
ALLOWED_PAT_SCOPES = frozenset({GLUCOSE_READ_SCOPE, INGEST_WRITE_SCOPE})
PAT_GLUCOSE_PATH = "/api/v1/glucose/current"
INGEST_WRITE_PREFIX = "/api/v1/ingest/"


def generate_personal_access_token() -> str:
    """Returns a new high-entropy personal access token."""
    return f"{PAT_PREFIX}{secrets.token_urlsafe(32)}"


def hash_personal_access_token(token: str) -> str:
    """Returns the SHA-256 hex digest stored for a personal access token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def personal_access_token_prefix(token: str) -> str:
    """Returns a short display prefix that does not reveal the secret."""
    return token[:12]


def normalize_pat_scopes(scopes: list[str] | None) -> list[str]:
    """Keeps only recognized PAT scopes, defaulting to glucose read."""
    requested = [scope.strip() for scope in (scopes or [GLUCOSE_READ_SCOPE]) if scope.strip()]
    cleaned = [scope for scope in requested if scope in ALLOWED_PAT_SCOPES]
    return cleaned or [GLUCOSE_READ_SCOPE]


def pat_allows_request(path: str, method: str, scopes: list[str]) -> bool:
    """Returns True when a PAT scope covers the requested HTTP method and path."""
    if method == "GET" and path == PAT_GLUCOSE_PATH and GLUCOSE_READ_SCOPE in scopes:
        return True
    if method == "POST" and path.startswith(INGEST_WRITE_PREFIX) and INGEST_WRITE_SCOPE in scopes:
        return True
    return False
