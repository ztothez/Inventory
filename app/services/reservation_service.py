from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.material import Material
from app.models.work_order import WorkOrder
from app.services.inventory_service import adjust_reserved

RESERVABLE_STATUSES = {"pending", "in_progress"}


def reserve_for_work_order(
    db: Session,
    *,
    work_order: WorkOrder,
    material: Material,
    created_by: str,
) -> None:
    if work_order.status not in RESERVABLE_STATUSES:
        return
    qty = float(work_order.required_quantity or 0)
    if qty <= 0:
        return
    adjust_reserved(
        db,
        material=material,
        delta=qty,
        reason="Reserve on work order create/update",
        created_by=created_by,
        work_order_id=work_order.id,
    )


def unreserve_for_work_order(
    db: Session,
    *,
    work_order: WorkOrder,
    material: Material,
    created_by: str,
) -> None:
    if work_order.status not in RESERVABLE_STATUSES:
        return
    qty = float(work_order.required_quantity or 0)
    if qty <= 0:
        return
    adjust_reserved(
        db,
        material=material,
        delta=-qty,
        reason="Unreserve on work order delete/material change/qty change",
        created_by=created_by,
        work_order_id=work_order.id,
    )
