from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    admin_username: str | None
    admin_password: str | None
    allowed_hosts: tuple[str, ...]
    seed_demo_data: bool
    docs_enabled: bool
    csrf_cookie_secure: bool

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def auth_enabled(self) -> bool:
        return bool(self.admin_username and self.admin_password)

    def validate(self) -> None:
        if not self.is_production:
            return

        if not self.auth_enabled:
            raise RuntimeError("APP_BASIC_AUTH_USERNAME and APP_BASIC_AUTH_PASSWORD must be set in production.")
        if self.admin_password and len(self.admin_password) < 16:
            raise RuntimeError("APP_BASIC_AUTH_PASSWORD must be at least 16 characters in production.")
        if not self.allowed_hosts:
            raise RuntimeError("ALLOWED_HOSTS must be set in production.")
        if "*" in self.allowed_hosts:
            raise RuntimeError("ALLOWED_HOSTS cannot contain '*' in production.")
        if self.seed_demo_data:
            raise RuntimeError("SEED_DEMO_DATA must be false in production.")
        if self.docs_enabled:
            raise RuntimeError("ENABLE_DOCS must be false in production.")
        if not self.csrf_cookie_secure:
            raise RuntimeError("CSRF_COOKIE_SECURE must be true in production.")


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache
def get_settings() -> Settings:
    app_env = os.getenv("APP_ENV", "development")
    default_docs = app_env.lower() != "production"
    allowed_hosts_raw = os.getenv("ALLOWED_HOSTS")
    if allowed_hosts_raw is None:
        allowed_hosts_raw = "" if app_env.lower() == "production" else "127.0.0.1,localhost"
    allowed_hosts = tuple(
        host.strip()
        for host in allowed_hosts_raw.split(",")
        if host.strip()
    )
    settings = Settings(
        app_env=app_env,
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'pipe_system.db'}"),
        admin_username=os.getenv("APP_BASIC_AUTH_USERNAME"),
        admin_password=os.getenv("APP_BASIC_AUTH_PASSWORD"),
        allowed_hosts=allowed_hosts,
        seed_demo_data=_parse_bool(os.getenv("SEED_DEMO_DATA"), default=app_env.lower() != "production"),
        docs_enabled=_parse_bool(os.getenv("ENABLE_DOCS"), default=default_docs),
        csrf_cookie_secure=_parse_bool(os.getenv("CSRF_COOKIE_SECURE"), default=app_env.lower() == "production"),
    )
    settings.validate()
    return settings


settings = get_settings()
DATABASE_URL = settings.database_url
