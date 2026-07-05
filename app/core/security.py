from __future__ import annotations

import secrets
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from starlette.responses import PlainTextResponse

from app.core.config import settings

security = HTTPBasic(auto_error=False)
CSRF_COOKIE_NAME = "csrf_token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def is_auth_configured() -> bool:
    return settings.auth_enabled


def require_authenticated_user(
    credentials: HTTPBasicCredentials | None,
) -> None:
    if not is_auth_configured():
        return
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Basic"},
        )

    valid_username = secrets.compare_digest(credentials.username, settings.admin_username or "")
    valid_password = secrets.compare_digest(credentials.password, settings.admin_password or "")
    if valid_username and valid_password:
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials.",
        headers={"WWW-Authenticate": "Basic"},
    )


def get_csrf_token(request: Request) -> str:
    token = getattr(request.state, "csrf_token", None)
    if token:
        return token

    token = request.cookies.get(CSRF_COOKIE_NAME)
    if token:
        request.state.csrf_token = token
        return token

    token = secrets.token_urlsafe(32)
    request.state.csrf_token = token
    return token


async def validate_csrf(request: Request) -> PlainTextResponse | None:
    if request.method in SAFE_METHODS or request.url.path.startswith("/static/"):
        get_csrf_token(request)
        return None

    expected_token = request.cookies.get(CSRF_COOKIE_NAME)
    if not expected_token:
        return PlainTextResponse("CSRF validation failed.", status_code=status.HTTP_403_FORBIDDEN)

    supplied_token = request.headers.get("x-csrf-token")
    content_type = request.headers.get("content-type", "")
    if "application/x-www-form-urlencoded" in content_type:
        body = await request.body()
        form_data = parse_qs(body.decode("utf-8", errors="ignore"))
        supplied_token = supplied_token or form_data.get("csrf_token", [None])[0]
    elif "multipart/form-data" in content_type:
        body = await request.body()
        marker = b'Content-Disposition: form-data; name="csrf_token"'
        marker_idx = body.find(marker)
        if marker_idx >= 0:
            value_start = body.find(b"\r\n\r\n", marker_idx)
            if value_start >= 0:
                value_start += 4
                value_end = body.find(b"\r\n", value_start)
                if value_end >= 0:
                    supplied_token = supplied_token or body[value_start:value_end].decode("utf-8", errors="ignore")

    if not supplied_token or not secrets.compare_digest(str(supplied_token), expected_token):
        return PlainTextResponse("CSRF validation failed.", status_code=status.HTTP_403_FORBIDDEN)

    return None


def apply_security_headers(request: Request, response) -> None:
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    )
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


def ensure_csrf_cookie(request: Request, response) -> None:
    if request.cookies.get(CSRF_COOKIE_NAME):
        return

    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=get_csrf_token(request),
        secure=settings.csrf_cookie_secure,
        httponly=True,
        samesite="lax",
    )
