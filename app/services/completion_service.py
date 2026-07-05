from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.consumption import JobConsumption
from app.models.work_order import WorkOrder
from app.services.inventory_service import InventoryError, adjust_reserved, adjust_stock, ensure_can_consume


class CompletionError(Exception):
    pass


def complete_work_order(
    db: Session,
    *,
    work_order: WorkOrder,
    actual_quantity: float,
    scrap_quantity: float,
    leftover_quantity: float = 0,
    created_by: str = "operator",
) -> None:
    if work_order.status == "completed":
        raise CompletionError("Work order is already completed.")
    if work_order.status == "cancelled":
        raise CompletionError("Cancelled work orders cannot be completed.")

    if actual_quantity <= 0:
        raise CompletionError("Bars used must be greater than zero.")

    material = work_order.material
    if material is None:
        raise CompletionError("Work order must have a linked material before completion.")

    bar_length_mm = int(material.standard_length_mm or 0)
    if bar_length_mm <= 0:
        raise CompletionError("Material stock length is not configured.")

    bars_used = float(actual_quantity)
    scrap_length_mm = int(max(float(scrap_quantity), 0.0))
    leftover_length_mm = int(max(float(leftover_quantity), 0.0))
    total_length_taken_mm = bars_used * bar_length_mm
    if leftover_length_mm > total_length_taken_mm:
        raise CompletionError("Reusable remnant cannot exceed the total stock length pulled for the job.")
    if scrap_length_mm + leftover_length_mm > total_length_taken_mm:
        raise CompletionError("Scrap plus reusable remnant cannot exceed the total stock length pulled.")

    returned_bars = leftover_length_mm / bar_length_mm if leftover_length_mm > 0 else 0.0
    net_consumed_bars = max(bars_used - returned_bars, 0.0)

    try:
        ensure_can_consume(material, bars_used)
    except InventoryError as exc:
        raise CompletionError(str(exc)) from exc

    # If this work order was reserving stock, release that reservation on completion.
    if work_order.status in {"pending", "in_progress"}:
        if work_order.required_quantity and work_order.required_quantity > 0:
            adjust_reserved(
                db,
                material=material,
                delta=-float(work_order.required_quantity),
                reason="Unreserve on job completion",
                created_by=created_by,
                work_order_id=work_order.id,
            )

    adjust_stock(
        db,
        material=material,
        delta=-bars_used,
        reason="Bars pulled for job completion",
        created_by=created_by,
        work_order_id=work_order.id,
        transaction_type="consume",
    )

    if leftover_length_mm > 0:
        adjust_stock(
            db,
            material=material,
            delta=returned_bars,
            reason="Reusable remnant returned on completion",
            created_by=created_by,
            work_order_id=work_order.id,
            transaction_type="add",
        )

    work_order.status = "completed"
    work_order.priority = None

    consumption = JobConsumption(
        work_order_id=work_order.id,
        material_id=material.id,
        theoretical_quantity=work_order.required_quantity,
        actual_quantity=bars_used,
        scrap_quantity=scrap_length_mm / bar_length_mm if scrap_length_mm > 0 else 0.0,
        leftover_quantity=returned_bars,
        bars_used=bars_used,
        scrap_length_mm=scrap_length_mm,
        leftover_length_mm=leftover_length_mm,
        net_consumed_quantity=net_consumed_bars,
        confirmed_by=created_by,
    )
    db.add(consumption)
