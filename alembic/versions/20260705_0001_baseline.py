"""baseline schema

Revision ID: 20260705_0001
Revises:
Create Date: 2026-07-05
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260705_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_app_users_id"), "app_users", ["id"], unique=False)
    op.create_index(op.f("ix_app_users_role"), "app_users", ["role"], unique=False)
    op.create_index(op.f("ix_app_users_username"), "app_users", ["username"], unique=True)

    op.create_table(
        "customers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_customers_id"), "customers", ["id"], unique=False)
    op.create_index(op.f("ix_customers_name"), "customers", ["name"], unique=True)

    op.create_table(
        "materials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("dimensions", sa.String(), nullable=False),
        sa.Column("standard_length_mm", sa.Integer(), nullable=False),
        sa.Column("stock_quantity", sa.Float(), nullable=False),
        sa.Column("reserved_quantity", sa.Float(), nullable=False),
        sa.Column("reorder_threshold", sa.Float(), nullable=False),
        sa.Column("location", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_materials_code"), "materials", ["code"], unique=True)
    op.create_index(op.f("ix_materials_id"), "materials", ["id"], unique=False)

    op.create_table(
        "work_orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_order_number", sa.String(), nullable=False),
        sa.Column("customer", sa.String(), nullable=True),
        sa.Column("customer_id", sa.Integer(), nullable=True),
        sa.Column("product", sa.String(), nullable=False),
        sa.Column("part", sa.String(), nullable=False),
        sa.Column("program", sa.String(), nullable=True),
        sa.Column("required_pieces", sa.Integer(), nullable=False),
        sa.Column("cut_length_mm", sa.Integer(), nullable=False),
        sa.Column("required_quantity", sa.Float(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column("cutting_time_seconds", sa.Integer(), nullable=True),
        sa.Column("source_filename", sa.String(), nullable=True),
        sa.Column("material_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_work_orders_customer_id"), "work_orders", ["customer_id"], unique=False)
    op.create_index(op.f("ix_work_orders_id"), "work_orders", ["id"], unique=False)
    op.create_index(op.f("ix_work_orders_status"), "work_orders", ["status"], unique=False)
    op.create_index(op.f("ix_work_orders_work_order_number"), "work_orders", ["work_order_number"], unique=True)

    op.create_table(
        "inventory_transactions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=True),
        sa.Column("change_amount", sa.Float(), nullable=False),
        sa.Column("transaction_type", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_inventory_transactions_created_at"), "inventory_transactions", ["created_at"], unique=False)
    op.create_index(op.f("ix_inventory_transactions_id"), "inventory_transactions", ["id"], unique=False)
    op.create_index(op.f("ix_inventory_transactions_material_id"), "inventory_transactions", ["material_id"], unique=False)
    op.create_index(op.f("ix_inventory_transactions_work_order_id"), "inventory_transactions", ["work_order_id"], unique=False)

    op.create_table(
        "job_consumptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("theoretical_quantity", sa.Float(), nullable=False),
        sa.Column("actual_quantity", sa.Float(), nullable=False),
        sa.Column("scrap_quantity", sa.Float(), nullable=False),
        sa.Column("leftover_quantity", sa.Float(), nullable=False),
        sa.Column("bars_used", sa.Float(), nullable=False),
        sa.Column("scrap_length_mm", sa.Integer(), nullable=False),
        sa.Column("leftover_length_mm", sa.Integer(), nullable=False),
        sa.Column("net_consumed_quantity", sa.Float(), nullable=False),
        sa.Column("confirmed_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_job_consumptions_id"), "job_consumptions", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_job_consumptions_id"), table_name="job_consumptions")
    op.drop_table("job_consumptions")
    op.drop_index(op.f("ix_inventory_transactions_work_order_id"), table_name="inventory_transactions")
    op.drop_index(op.f("ix_inventory_transactions_material_id"), table_name="inventory_transactions")
    op.drop_index(op.f("ix_inventory_transactions_id"), table_name="inventory_transactions")
    op.drop_index(op.f("ix_inventory_transactions_created_at"), table_name="inventory_transactions")
    op.drop_table("inventory_transactions")
    op.drop_index(op.f("ix_work_orders_work_order_number"), table_name="work_orders")
    op.drop_index(op.f("ix_work_orders_status"), table_name="work_orders")
    op.drop_index(op.f("ix_work_orders_id"), table_name="work_orders")
    op.drop_index(op.f("ix_work_orders_customer_id"), table_name="work_orders")
    op.drop_table("work_orders")
    op.drop_index(op.f("ix_materials_id"), table_name="materials")
    op.drop_index(op.f("ix_materials_code"), table_name="materials")
    op.drop_table("materials")
    op.drop_index(op.f("ix_customers_name"), table_name="customers")
    op.drop_index(op.f("ix_customers_id"), table_name="customers")
    op.drop_table("customers")
    op.drop_index(op.f("ix_app_users_username"), table_name="app_users")
    op.drop_index(op.f("ix_app_users_role"), table_name="app_users")
    op.drop_index(op.f("ix_app_users_id"), table_name="app_users")
    op.drop_table("app_users")
