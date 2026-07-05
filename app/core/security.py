from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy.orm import Session
from sqlalchemy.sql import func
from starlette.responses import PlainTextResponse

from app.core.config import settings
from app.models.user import AppUser

security = HTTPBasic(auto_error=False)
CSRF_COOKIE_NAME = "csrf_token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PASSWORD_ITERATIONS = 260_000
ROLE_LEVELS = {"viewer": 10, "operator": 20, "admin": 30}


def is_auth_configured() -> bool:
    return settings.auth_enabled


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        PASSWORD_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iterations_raw, salt_raw, digest_raw = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_raw)
        salt = base64.b64decode(salt_raw.encode("ascii"))
        expected = base64.b64decode(digest_raw.encode("ascii"))
    except (ValueError, TypeError):
        return False

    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


def ensure_bootstrap_admin(db: Session) -> None:
    if not settings.auth_enabled:
        return
    user = db.query(AppUser).filter(AppUser.username == settings.admin_username).first()
    password_hash = hash_password(settings.admin_password or "")
    if user is None:
        db.add(
            AppUser(
                username=settings.admin_username,
                password_hash=password_hash,
                role="admin",
                is_active=True,
            )
        )
    else:
        user.password_hash = password_hash
        user.role = "admin"
        user.is_active = True
    db.commit()


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Basic"},
    )


def require_authenticated_user(
    credentials: HTTPBasicCredentials | None,
    db: Session,
    *,
    minimum_role: str = "viewer",
) -> AppUser | None:
    if not is_auth_configured():
        return None
    if credentials is None:
        raise _unauthorized("Authentication required.")

    user = db.query(AppUser).filter(AppUser.username == credentials.username).first()
    if not user or not user.is_active or not verify_password(credentials.password, user.password_hash):
        raise _unauthorized("Invalid credentials.")

    required_level = ROLE_LEVELS.get(minimum_role, ROLE_LEVELS["viewer"])
    actual_level = ROLE_LEVELS.get(user.role, 0)
    if actual_level < required_level:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role.")

    user.last_login_at = func.now()
    db.commit()
    return user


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
