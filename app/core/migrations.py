from __future__ import annotations

from sqlalchemy import Engine, text


def _table_exists(engine: Engine, table_name: str) -> bool:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name = :name"),
            {"name": table_name},
        ).first()
        return row is not None


def _column_exists(engine: Engine, table_name: str, column_name: str) -> bool:
    with engine.connect() as conn:
        rows = conn.execute(text(f"PRAGMA table_info({table_name})")).all()
    return any(r[1] == column_name for r in rows)


def _column_notnull(engine: Engine, table_name: str, column_name: str) -> bool:
    with engine.connect() as conn:
        rows = conn.execute(text(f"PRAGMA table_info({table_name})")).all()
    for r in rows:
        if r[1] == column_name:
            return bool(r[3])
    return False


def _table_columns(engine: Engine, table_name: str) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text(f"PRAGMA table_info({table_name})")).all()
    return [r[1] for r in rows]


def apply_sqlite_migrations(engine: Engine) -> None:
    """
    Lightweight forward-only migrations for SQLite MVP.

    Keeps the app usable when we add columns/tables across iterations without
    requiring an external migration tool yet.
    """

    # materials.reserved_quantity (if an older DB exists)
    if _table_exists(engine, "materials") and not _column_exists(engine, "materials", "reserved_quantity"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE materials ADD COLUMN reserved_quantity FLOAT NOT NULL DEFAULT 0"))

    # inventory_transactions.created_by (if an older DB exists)
    if _table_exists(engine, "inventory_transactions") and not _column_exists(
        engine, "inventory_transactions", "created_by"
    ):
        with engine.begin() as conn:
            conn.execute(
                text("ALTER TABLE inventory_transactions ADD COLUMN created_by VARCHAR NOT NULL DEFAULT 'system'")
            )

    # inventory_transactions.reason (if an older DB exists)
    if _table_exists(engine, "inventory_transactions") and not _column_exists(engine, "inventory_transactions", "reason"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE inventory_transactions ADD COLUMN reason VARCHAR NOT NULL DEFAULT ''"))

    # customers table
    if not _table_exists(engine, "customers"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE customers (
                        id INTEGER PRIMARY KEY,
                        name VARCHAR NOT NULL UNIQUE,
                        created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                        archived_at DATETIME
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customers_name ON customers (name)"))

    # app users table for per-user authentication and roles
    if not _table_exists(engine, "app_users"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE app_users (
                        id INTEGER PRIMARY KEY,
                        username VARCHAR NOT NULL UNIQUE,
                        password_hash VARCHAR NOT NULL,
                        role VARCHAR NOT NULL DEFAULT 'operator',
                        is_active BOOLEAN NOT NULL DEFAULT 1,
                        created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                        last_login_at DATETIME
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_app_users_username ON app_users (username)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_app_users_role ON app_users (role)"))

    # job_consumptions.extra fields (if an older DB exists)
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "leftover_quantity"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN leftover_quantity FLOAT NOT NULL DEFAULT 0"))
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "confirmed_by"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN confirmed_by VARCHAR"))
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "bars_used"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN bars_used FLOAT NOT NULL DEFAULT 0"))
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "scrap_length_mm"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN scrap_length_mm INTEGER NOT NULL DEFAULT 0"))
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "leftover_length_mm"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN leftover_length_mm INTEGER NOT NULL DEFAULT 0"))
    if _table_exists(engine, "job_consumptions") and not _column_exists(engine, "job_consumptions", "net_consumed_quantity"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_consumptions ADD COLUMN net_consumed_quantity FLOAT NOT NULL DEFAULT 0"))

    # work_orders.pipe planning fields
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "required_pieces"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN required_pieces INTEGER NOT NULL DEFAULT 1"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "cut_length_mm"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN cut_length_mm INTEGER NOT NULL DEFAULT 0"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "priority"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN priority INTEGER"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "customer_id"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN customer_id INTEGER"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "cutting_time_seconds"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN cutting_time_seconds INTEGER"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "source_filename"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN source_filename VARCHAR"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "started_at"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN started_at DATETIME"))
    if _table_exists(engine, "work_orders") and not _column_exists(engine, "work_orders", "cancelled_at"):
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE work_orders ADD COLUMN cancelled_at DATETIME"))
    if _table_exists(engine, "work_orders") and _column_exists(engine, "work_orders", "cut_length_mm"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE work_orders
                    SET cut_length_mm = CAST(
                        COALESCE(required_quantity, 0) * COALESCE(
                            (SELECT standard_length_mm FROM materials WHERE materials.id = work_orders.material_id),
                            0
                        ) AS INTEGER
                    )
                    WHERE cut_length_mm = 0
                    """
                )
            )

    # Make material_id and customer nullable (SQLite requires table recreation to drop NOT NULL)
    if _table_exists(engine, "work_orders") and (
        _column_notnull(engine, "work_orders", "material_id")
        or _column_notnull(engine, "work_orders", "customer")
    ):
        source_columns = _table_columns(engine, "work_orders")
        with engine.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys = OFF"))
            conn.execute(
                text(
                    """
                    CREATE TABLE work_orders_new (
                        id INTEGER PRIMARY KEY,
                        work_order_number VARCHAR NOT NULL UNIQUE,
                        customer VARCHAR,
                        customer_id INTEGER,
                        product VARCHAR NOT NULL,
                        part VARCHAR NOT NULL,
                        program VARCHAR,
                        required_pieces INTEGER NOT NULL DEFAULT 1,
                        cut_length_mm INTEGER NOT NULL DEFAULT 0,
                        required_quantity FLOAT NOT NULL,
                        status VARCHAR NOT NULL DEFAULT 'pending',
                        priority INTEGER,
                        cutting_time_seconds INTEGER,
                        source_filename VARCHAR,
                        material_id INTEGER REFERENCES materials(id),
                        created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                        started_at DATETIME,
                        cancelled_at DATETIME
                    )
                    """
                )
            )
            target_columns = [
                "id",
                "work_order_number",
                "customer",
                "customer_id",
                "product",
                "part",
                "program",
                "required_pieces",
                "cut_length_mm",
                "required_quantity",
                "status",
                "priority",
                "cutting_time_seconds",
                "source_filename",
                "material_id",
                "created_at",
                "started_at",
                "cancelled_at",
            ]
            common_columns = [col for col in target_columns if col in source_columns]
            if not common_columns:
                raise RuntimeError("Cannot migrate work_orders: no compatible source columns found.")
            column_csv = ", ".join(common_columns)
            # common_columns is derived only from the hard-coded target_columns allowlist.
            conn.execute(text(f"INSERT INTO work_orders_new ({column_csv}) SELECT {column_csv} FROM work_orders"))  # nosec B608
            conn.execute(text("DROP TABLE work_orders"))
            conn.execute(text("ALTER TABLE work_orders_new RENAME TO work_orders"))
            conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_work_orders_work_order_number ON work_orders (work_order_number)")
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_orders_id ON work_orders (id)"))
            conn.execute(text("PRAGMA foreign_keys = ON"))

    # Clear stale priority numbers left on closed (cancelled/completed) work orders
    if _table_exists(engine, "work_orders"):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE work_orders SET priority = NULL WHERE status IN ('cancelled', 'completed') AND priority IS NOT NULL")
            )

    # Index on status: the work queue and dashboard filter by it constantly
    if _table_exists(engine, "work_orders"):
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_orders_status ON work_orders (status)"))
