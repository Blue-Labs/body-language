"""HTTP session gate helpers for Google login lockdown."""

from typing import Any

from fastapi import Request, Response, WebSocket

from body_language.auth.session import RollingSessionManager, SessionClaims

PUBLIC_EXACT_PATHS = {
    "/login",
    "/logout",
    "/privacy",
    "/privacy/delete",
    "/auth/google/start",
    "/auth/google/callback",
    "/auth/dev/login",
    "/api/v1/health",
}
INGEST_WRITE_PREFIX = "/api/v1/ingest/"


def request_is_https(request: Request) -> bool:
    """Returns True when the browser reached the app over HTTPS, including Nginx TLS."""
    forwarded = request.headers.get("x-forwarded-proto", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip().lower() == "https"
    return request.url.scheme == "https"


def is_public_http_request(path: str, method: str) -> bool:
    """Allows login, health, static assets, and device ingest writes without a session."""
    if path.startswith("/static/"):
        return True
    if path in PUBLIC_EXACT_PATHS:
        return True
    if method == "POST" and path.startswith(INGEST_WRITE_PREFIX):
        return True
    return False


def safe_local_next_path(next_path: str) -> str:
    """Returns a same-origin path, rejecting protocol-relative and absolute URLs."""
    cleaned = (next_path or "").strip() or "/"
    if not cleaned.startswith("/"):
        return "/"
    if cleaned.startswith("//") or cleaned.startswith("/\\"):
        return "/"
    if "://" in cleaned:
        return "/"
    return cleaned


def wants_html_response(request: Request) -> bool:
    """Detects browser navigations that should redirect to the login page."""
    if request.url.path.startswith("/api/") or request.url.path.startswith("/ws/"):
        return False
    accept = request.headers.get("accept", "")
    return "text/html" in accept or "*/*" in accept or not accept


def read_bearer_token(authorization_header: str | None) -> str | None:
    """Extracts a Bearer token from an Authorization header."""
    if not authorization_header:
        return None
    scheme, _, token = authorization_header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    cleaned = token.strip()
    return cleaned or None


def read_session_claims(
    cookies: Any,
    session_mgr: RollingSessionManager,
) -> SessionClaims | None:
    """Returns validated session claims from the rolling cookie, or None."""
    token = cookies.get(RollingSessionManager.COOKIE_NAME)
    if not token:
        return None
    try:
        return session_mgr.verify_token(token)
    except ValueError:
        return None


def apply_session_cookie(
    response: Response,
    token: str,
    ttl_days: int,
    secure: bool,
) -> None:
    """Writes the HTTPOnly rolling session cookie."""
    response.set_cookie(
        key=RollingSessionManager.COOKIE_NAME,
        value=token,
        max_age=ttl_days * 86400,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, secure: bool) -> None:
    """Expires the rolling session cookie."""
    response.delete_cookie(
        key=RollingSessionManager.COOKIE_NAME,
        path="/",
        httponly=True,
        secure=secure,
        samesite="lax",
    )


def websocket_session_claims(
    websocket: WebSocket,
    session_mgr: RollingSessionManager,
) -> SessionClaims | None:
    """Reads the session cookie from a WebSocket handshake."""
    return read_session_claims(websocket.cookies, session_mgr)
