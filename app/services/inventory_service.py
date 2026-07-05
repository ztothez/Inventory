from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.material import Material
from app.models.transaction import InventoryTransaction


class InventoryError(Exception):
    pass


def log_transaction(
    db: Session,
    *,
    material_id: int,
    work_order_id: int | None,
    change_amount: float,
    transaction_type: str,
    reason: str,
    created_by: str,
) -> None:
    tx = InventoryTransaction(
        material_id=material_id,
        work_order_id=work_order_id,
        change_amount=change_amount,
        transaction_type=transaction_type,
        reason=reason,
        created_by=created_by,
    )
    db.add(tx)


def adjust_stock(
    db: Session,
    *,
    material: Material,
    delta: float,
    reason: str,
    created_by: str,
    work_order_id: int | None = None,
    transaction_type: str = "adjust",
) -> None:
    new_stock = float(material.stock_quantity or 0) + float(delta)
    material.stock_quantity = new_stock
    log_transaction(
        db,
        material_id=material.id,
        work_order_id=work_order_id,
        change_amount=delta,
        transaction_type=transaction_type,
        reason=reason,
        created_by=created_by,
    )


def adjust_reserved(
    db: Session,
    *,
    material: Material,
    delta: float,
    reason: str,
    created_by: str,
    work_order_id: int | None = None,
) -> None:
    current_reserved = float(material.reserved_quantity or 0)
    requested_delta = float(delta)
    new_reserved = current_reserved + requested_delta
    if new_reserved < 0:
        applied_delta = -current_reserved
        new_reserved = 0.0
    else:
        applied_delta = requested_delta

    if applied_delta == 0:
        material.reserved_quantity = new_reserved
        return

    material.reserved_quantity = new_reserved
    tx_type = "reserve" if applied_delta >= 0 else "unreserve"
    log_transaction(
        db,
        material_id=material.id,
        work_order_id=work_order_id,
        change_amount=applied_delta,
        transaction_type=tx_type,
        reason=reason,
        created_by=created_by,
    )


def ensure_can_consume(material: Material, amount: float) -> None:
    if amount <= 0:
        raise InventoryError("Consumption amount must be greater than zero.")
    # Negative inventory is allowed (work can proceed even if stock is not yet received).


def ensure_can_reserve(material: Material, amount: float) -> None:
    if amount <= 0:
        raise InventoryError("Reservation amount must be greater than zero.")
    # Negative inventory is allowed (reservations can exceed current stock).
