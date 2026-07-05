"""Test environment must be configured before any app module is imported,
because app.core.config caches settings at import time."""

import os
import tempfile
from pathlib import Path

TEST_DB = Path(tempfile.mkdtemp(prefix="pipe-system-tests-")) / "app.sqlite3"

os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("APP_BASIC_AUTH_USERNAME", "tester")
os.environ.setdefault("APP_BASIC_AUTH_PASSWORD", "testing-password-123")
os.environ.setdefault("ALLOWED_HOSTS", "testserver,127.0.0.1,localhost")
os.environ.setdefault("CSRF_COOKIE_SECURE", "false")
os.environ.setdefault("SEED_DEMO_DATA", "false")
os.environ.setdefault("ENABLE_DOCS", "false")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{TEST_DB}")
