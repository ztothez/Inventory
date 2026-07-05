from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.material import Material
from app.models.work_order import WorkOrder
from app.services.inventory_service import adjust_reserved

RESERVABLE_STATUSES = {"pending", "in_progress"}


def _adjust_work_order_reservation(
    db: Session,
    *,
    work_order: WorkOrder,
    material: Material,
    created_by: str,
    multiplier: int,
    reason: str,
) -> None:
    if work_order.status not in RESERVABLE_STATUSES:
        return
    qty = float(work_order.required_quantity or 0)
    if qty <= 0:
        return
    adjust_reserved(
        db,
        material=material,
        delta=qty * multiplier,
        reason=reason,
        created_by=created_by,
        work_order_id=work_order.id,
    )


def reserve_for_work_order(
    db: Session,
    *,
    work_order: WorkOrder,
    material: Material,
    created_by: str,
) -> None:
    _adjust_work_order_reservation(
        db,
        work_order=work_order,
        material=material,
        created_by=created_by,
        multiplier=1,
        reason="Reserve on work order create/update",
    )


def unreserve_for_work_order(
    db: Session,
    *,
    work_order: WorkOrder,
    material: Material,
    created_by: str,
) -> None:
    _adjust_work_order_reservation(
        db,
        work_order=work_order,
        material=material,
        created_by=created_by,
        multiplier=-1,
        reason="Unreserve on work order delete/material change/qty change",
    )
