from __future__ import annotations

import csv
import io
import math
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.security import HTTPBasicCredentials
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine, get_db
from app.core.migrations import apply_sqlite_migrations
from app.core.observability import configure_logging, metrics_response, record_request
from app.core.security import (
    apply_security_headers,
    ensure_bootstrap_admin,
    ensure_csrf_cookie,
    get_csrf_token,
    require_authenticated_user,
    security,
    validate_csrf,
)
from app.models import Customer, InventoryTransaction, JobConsumption, Material, WorkOrder
from app.services.completion_service import CompletionError, complete_work_order
from app.services.inventory_service import InventoryError, adjust_reserved, adjust_stock, log_transaction
from app.services.lst_parser import parse_lst
from app.services.reservation_service import reserve_for_work_order, unreserve_for_work_order

STATUS_CHOICES = {"pending", "in_progress", "completed", "cancelled"}
OPEN_STATUSES = {"pending", "in_progress"}
MAX_LST_FILES = 50
MAX_LST_FILE_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 100

configure_logging()

@asynccontextmanager
async def lifespan(app: FastAPI):
    apply_sqlite_migrations(engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_bootstrap_admin(db)
    finally:
        db.close()
    if settings.seed_demo_data:
        seed_data()
    yield


app = FastAPI(
    title="Pipe Production & Inventory Sync System",
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
    lifespan=lifespan,
)

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def add_security_controls(request: Request, call_next):
    request.state.request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    started_at = time.perf_counter()
    csrf_error = await validate_csrf(request)
    if csrf_error is not None:
        response = csrf_error
        ensure_csrf_cookie(request, response)
        apply_security_headers(request, response)
        response.headers["X-Request-ID"] = request.state.request_id
        record_request(request, response.status_code, time.perf_counter() - started_at)
        return response

    response = await call_next(request)
    ensure_csrf_cookie(request, response)
    apply_security_headers(request, response)
    response.headers["X-Request-ID"] = request.state.request_id
    record_request(request, response.status_code, time.perf_counter() - started_at)
    return response


def render_template(request: Request, template_name: str, context: dict, status_code: int = 200) -> HTMLResponse:
    full_context = {
        "csrf_token": get_csrf_token(request),
        "format_duration": format_duration,
        **context,
    }
    return templates.TemplateResponse(request, template_name, full_context, status_code=status_code)


async def require_form_auth(
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> None:
    require_authenticated_user(credentials, db, minimum_role="operator")


def parse_required_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field_name} is required.")
    return cleaned


def parse_float(value: float | str, field_name: str, *, minimum: float | None = None) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{field_name} must be a valid number.") from exc
    if not math.isfinite(parsed):
        raise HTTPException(status_code=400, detail=f"{field_name} must be a valid number.")
    if minimum is not None and parsed < minimum:
        raise HTTPException(status_code=400, detail=f"{field_name} must be at least {minimum}.")
    return parsed


def parse_int(value: int | str, field_name: str, *, minimum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{field_name} must be a whole number.") from exc
    if minimum is not None and parsed < minimum:
        raise HTTPException(status_code=400, detail=f"{field_name} must be at least {minimum}.")
    return parsed


def parse_optional_int(value: str | None, field_name: str, *, minimum: int | None = None) -> int | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = int(cleaned)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{field_name} must be a whole number.") from exc
    if minimum is not None and parsed < minimum:
        raise HTTPException(status_code=400, detail=f"{field_name} must be at least {minimum}.")
    return parsed


def parse_status(value: str) -> str:
    if value not in STATUS_CHOICES:
        raise HTTPException(status_code=400, detail="Invalid work order status.")
    return value


def format_duration(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    total = max(int(seconds), 0)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def calculate_required_bars(material: Material, required_pieces: int, cut_length_mm: int) -> float:
    stock_length_mm = int(material.standard_length_mm or 0)
    if stock_length_mm <= 0:
        raise HTTPException(status_code=400, detail="Material stock length must be greater than zero.")
    total_length_mm = required_pieces * cut_length_mm
    if total_length_mm <= 0:
        raise HTTPException(status_code=400, detail="Required total length must be greater than zero.")
    return total_length_mm / stock_length_mm


PAGE_SIZE = 25


@app.get("/healthz")
async def healthz(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "error"}, status_code=503)
    return {"status": "ok"}


@app.get("/metrics")
async def metrics(
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    return metrics_response()


@app.get("/", response_class=HTMLResponse)
async def work_queue(
    request: Request,
    error: str | None = None,
    q: str = "",
    page: int = 1,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    page = max(1, page)
    search = q.strip()

    base_open = (
        db.query(WorkOrder)
        .options(joinedload(WorkOrder.material))
        .filter(WorkOrder.status.in_(OPEN_STATUSES))
    )
    base_closed = (
        db.query(WorkOrder)
        .options(joinedload(WorkOrder.material))
        .filter(~WorkOrder.status.in_(OPEN_STATUSES))
    )

    if search:
        like = f"%{search}%"
        from sqlalchemy import or_
        flt = or_(
            WorkOrder.work_order_number.ilike(like),
            WorkOrder.customer.ilike(like),
            WorkOrder.product.ilike(like),
            WorkOrder.part.ilike(like),
            WorkOrder.status.ilike(like),
        )
        base_open = base_open.filter(flt)
        base_closed = base_closed.filter(flt)

    open_orders = base_open.order_by(
        case((WorkOrder.priority.is_(None), 1), else_=0).asc(),
        WorkOrder.priority.asc(),
        WorkOrder.id.asc(),
    ).all()
    closed_orders = base_closed.order_by(WorkOrder.created_at.desc(), WorkOrder.id.desc()).all()

    all_orders = [*open_orders, *closed_orders]
    total = len(all_orders)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, total_pages)
    offset = (page - 1) * PAGE_SIZE
    work_orders = all_orders[offset: offset + PAGE_SIZE]

    return render_template(request, "work_orders.html", {
        "work_orders": work_orders,
        "error": error,
        "q": search,
        "page": page,
        "total_pages": total_pages,
        "total": total,
    })


def _reorder_open_priorities(db: Session, *, work_order_id: int, new_priority: int | None) -> None:
    """
    Enforces unique contiguous priorities (1..N) across open work orders.
    If new_priority is None, the work order is appended to the end.
    """
    open_orders = (
        db.query(WorkOrder)
        .filter(WorkOrder.status.in_(OPEN_STATUSES))
        .order_by(
            case((WorkOrder.priority.is_(None), 1), else_=0).asc(),
            WorkOrder.priority.asc(),
            WorkOrder.id.asc(),
        )
        .all()
    )

    current = next((wo for wo in open_orders if wo.id == work_order_id), None)
    if current is None:
        return

    others = [wo for wo in open_orders if wo.id != work_order_id]
    insert_idx = len(others) if new_priority is None else max(0, min(int(new_priority) - 1, len(others)))
    ordered = [*others[:insert_idx], current, *others[insert_idx:]]
    for idx, wo in enumerate(ordered, start=1):
        wo.priority = idx


def _compact_open_priorities(db: Session) -> None:
    open_orders = (
        db.query(WorkOrder)
        .filter(WorkOrder.status.in_(OPEN_STATUSES))
        .order_by(
            case((WorkOrder.priority.is_(None), 1), else_=0).asc(),
            WorkOrder.priority.asc(),
            WorkOrder.id.asc(),
        )
        .all()
    )
    for idx, wo in enumerate(open_orders, start=1):
        wo.priority = idx


@app.get("/work-orders/new", response_class=HTMLResponse)
async def work_order_new(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    materials = db.query(Material).order_by(Material.code.asc()).all()
    customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
    return render_template(
        request,
        "work_order_form.html",
        {
            "title": "New Work Order",
            "action": "/work-orders/new",
            "submit_label": "Create",
            "materials": materials,
            "customers": customers,
            "form": {"status": "pending", "required_pieces": 1},
            "error": None,
        },
    )


@app.post("/work-orders/new")
async def work_order_create(
    request: Request,
    work_order_number: str = Form(...),
    customer: str = Form(...),
    customer_id: str = Form(""),
    product: str = Form(...),
    part: str = Form(...),
    program: str = Form(""),
    priority: str = Form(""),
    material_id: int = Form(...),
    required_pieces: int = Form(...),
    cut_length_mm: int = Form(...),
    status: str = Form("pending"),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    work_order_number = parse_required_text(work_order_number, "Work order number")
    customer = parse_required_text(customer, "Customer")
    product = parse_required_text(product, "Product")
    part = parse_required_text(part, "Part")
    program = program.strip()
    parsed_priority = parse_optional_int(priority, "Priority", minimum=1)
    required_pieces = parse_int(required_pieces, "Required pieces", minimum=1)
    cut_length_mm = parse_int(cut_length_mm, "Cut length", minimum=1)
    status = parse_status(status)
    if status not in OPEN_STATUSES:
        raise HTTPException(status_code=400, detail="New work orders must start as pending or in progress.")
    material = db.query(Material).filter(Material.id == material_id).first()
    if not material:
        raise HTTPException(status_code=400, detail="Material not found")
    required_quantity = calculate_required_bars(material, required_pieces, cut_length_mm)

    selected_customer_id: int | None = None
    customer_id_int = int(customer_id) if customer_id and customer_id.strip().isdigit() else None
    if customer_id_int is not None:
        selected = db.query(Customer).filter(Customer.id == customer_id_int).first()
        if selected and not selected.archived_at:
            selected_customer_id = selected.id
            customer = selected.name

    wo = WorkOrder(
        work_order_number=work_order_number,
        customer=customer,
        customer_id=selected_customer_id,
        product=product,
        part=part,
        program=program or None,
        material_id=material_id,
        required_pieces=required_pieces,
        cut_length_mm=cut_length_mm,
        required_quantity=required_quantity,
        status=status,
        priority=parsed_priority,
    )
    db.add(wo)

    try:
        db.flush()  # get id for reservation tx link
        if wo.status in OPEN_STATUSES:
            _reorder_open_priorities(db, work_order_id=wo.id, new_priority=parsed_priority)
        reserve_for_work_order(db, work_order=wo, material=material, created_by="operator")
        db.commit()
    except InventoryError as exc:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
        return render_template(
            request,
            "work_order_form.html",
            {
                "title": "New Work Order",
                "action": "/work-orders/new",
                "submit_label": "Create",
                "materials": materials,
                "customers": customers,
                "form": {
                    "work_order_number": work_order_number,
                    "customer": customer,
                    "customer_id": selected_customer_id,
                    "product": product,
                    "part": part,
                    "program": program,
                    "priority": parsed_priority,
                    "material_id": material_id,
                    "required_pieces": required_pieces,
                    "cut_length_mm": cut_length_mm,
                    "required_quantity": required_quantity,
                    "status": status,
                },
                "error": str(exc),
            },
            status_code=400,
        )
    except IntegrityError:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
        return render_template(
            request,
            "work_order_form.html",
            {
                "title": "New Work Order",
                "action": "/work-orders/new",
                "submit_label": "Create",
                "materials": materials,
                "customers": customers,
                "form": {
                    "work_order_number": work_order_number,
                    "customer": customer,
                    "customer_id": selected_customer_id,
                    "product": product,
                    "part": part,
                    "program": program,
                    "priority": parsed_priority,
                    "material_id": material_id,
                    "required_pieces": required_pieces,
                    "cut_length_mm": cut_length_mm,
                    "required_quantity": required_quantity,
                    "status": status,
                },
                "error": "Work order number must be unique.",
            },
            status_code=400,
        )

    return RedirectResponse(url="/", status_code=303)


@app.get("/work-orders/{work_order_id}", response_class=HTMLResponse)
async def work_order_detail(
    work_order_id: int,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    work_order = (
        db.query(WorkOrder)
        .options(joinedload(WorkOrder.material))
        .filter(WorkOrder.id == work_order_id)
        .first()
    )
    if not work_order:
        raise HTTPException(status_code=404, detail="Work order not found")

    recent_transactions = (
        db.query(InventoryTransaction)
        .filter(InventoryTransaction.work_order_id == work_order_id)
        .order_by(InventoryTransaction.created_at.desc())
        .limit(50)
        .all()
    )

    return render_template(
        request,
        "job_detail.html",
        {
            "work_order": work_order,
            "transactions": recent_transactions,
            "error": None,
        },
    )


@app.get("/work-orders/{work_order_id}/edit", response_class=HTMLResponse)
async def work_order_edit(
    work_order_id: int,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    wo = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
    if not wo:
        raise HTTPException(status_code=404, detail="Work order not found")
    materials = db.query(Material).order_by(Material.code.asc()).all()
    customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
    return render_template(
        request,
        "work_order_form.html",
        {
            "title": "Edit Work Order",
            "action": f"/work-orders/{work_order_id}/edit",
            "submit_label": "Save",
            "materials": materials,
            "customers": customers,
            "form": {
                "work_order_number": wo.work_order_number,
                "customer": wo.customer,
                "customer_id": wo.customer_id,
                "product": wo.product,
                "part": wo.part,
                "program": wo.program or "",
                "priority": wo.priority,
                "material_id": wo.material_id,
                "required_pieces": wo.required_pieces,
                "cut_length_mm": wo.cut_length_mm,
                "required_quantity": wo.required_quantity,
                "status": wo.status,
            },
            "error": None,
        },
    )


@app.post("/work-orders/{work_order_id}/edit")
async def work_order_update(
    work_order_id: int,
    request: Request,
    work_order_number: str = Form(...),
    customer: str = Form(...),
    customer_id: str = Form(""),
    product: str = Form(...),
    part: str = Form(...),
    program: str = Form(""),
    priority: str = Form(""),
    material_id: int = Form(...),
    required_pieces: int = Form(...),
    cut_length_mm: int = Form(...),
    status: str = Form("pending"),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    work_order_number = parse_required_text(work_order_number, "Work order number")
    customer = parse_required_text(customer, "Customer")
    product = parse_required_text(product, "Product")
    part = parse_required_text(part, "Part")
    program = program.strip()
    parsed_priority = parse_optional_int(priority, "Priority", minimum=1)
    required_pieces = parse_int(required_pieces, "Required pieces", minimum=1)
    cut_length_mm = parse_int(cut_length_mm, "Cut length", minimum=1)
    status = parse_status(status)
    wo = db.query(WorkOrder).options(joinedload(WorkOrder.material)).filter(WorkOrder.id == work_order_id).first()
    if not wo:
        raise HTTPException(status_code=404, detail="Work order not found")

    new_material = db.query(Material).filter(Material.id == material_id).first()
    if not new_material:
        raise HTTPException(status_code=400, detail="Material not found")
    required_quantity = calculate_required_bars(new_material, required_pieces, cut_length_mm)

    old_status = wo.status
    new_status = status

    try:
        old_priority = wo.priority

        selected_customer_id: int | None = None
        customer_id_int = int(customer_id) if customer_id and customer_id.strip().isdigit() else None
        if customer_id_int is not None:
            selected = db.query(Customer).filter(Customer.id == customer_id_int).first()
            if selected and not selected.archived_at:
                selected_customer_id = selected.id
                customer = selected.name

        if old_status != "completed" and new_status == "completed":
            raise InventoryError("Use the Complete Job action so stock consumption and scrap are recorded.")

        old_is_open = old_status in OPEN_STATUSES
        new_is_open = new_status in OPEN_STATUSES
        old_material = wo.material
        old_qty = float(wo.required_quantity or 0)
        new_qty = required_quantity
        material_changed = old_material is None or old_material.id != new_material.id

        if old_is_open and old_material is not None:
            if not new_is_open or material_changed:
                unreserve_for_work_order(db, work_order=wo, material=old_material, created_by="operator")
            else:
                delta = new_qty - old_qty
                if abs(delta) > 0:
                    adjust_reserved(
                        db,
                        material=old_material,
                        delta=delta,
                        reason="Reserve adjustment on work order edit",
                        created_by="operator",
                        work_order_id=wo.id,
                    )

        wo.material_id = new_material.id
        wo.required_pieces = required_pieces
        wo.cut_length_mm = cut_length_mm
        wo.required_quantity = required_quantity

        wo.work_order_number = work_order_number
        wo.customer = customer
        wo.customer_id = selected_customer_id
        wo.product = product
        wo.part = part
        wo.program = program or None

        wo.status = status

        if new_is_open and (not old_is_open or material_changed):
            reserve_for_work_order(db, work_order=wo, material=new_material, created_by="operator")

        wo.priority = parsed_priority if new_is_open else None

        # Re-sequence open priorities if this order remains in the open queue
        if new_is_open:
            if parsed_priority != old_priority or not old_is_open:
                _reorder_open_priorities(db, work_order_id=wo.id, new_priority=parsed_priority)
        else:
            db.flush()
            _compact_open_priorities(db)

        db.commit()
    except InventoryError as exc:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
        return render_template(
            request,
            "work_order_form.html",
            {
                "title": "Edit Work Order",
                "action": f"/work-orders/{work_order_id}/edit",
                "submit_label": "Save",
                "materials": materials,
                "customers": customers,
                "form": {
                    "work_order_number": work_order_number,
                    "customer": customer,
                    "customer_id": selected_customer_id,
                    "product": product,
                    "part": part,
                    "program": program,
                    "priority": parsed_priority,
                    "material_id": material_id,
                    "required_pieces": required_pieces,
                    "cut_length_mm": cut_length_mm,
                    "required_quantity": required_quantity,
                    "status": status,
                },
                "error": str(exc),
            },
            status_code=400,
        )
    except IntegrityError:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
        return render_template(
            request,
            "work_order_form.html",
            {
                "title": "Edit Work Order",
                "action": f"/work-orders/{work_order_id}/edit",
                "submit_label": "Save",
                "materials": materials,
                "customers": customers,
                "form": {
                    "work_order_number": work_order_number,
                    "customer": customer,
                    "customer_id": selected_customer_id,
                    "product": product,
                    "part": part,
                    "program": program,
                    "priority": parsed_priority,
                    "material_id": material_id,
                    "required_pieces": required_pieces,
                    "cut_length_mm": cut_length_mm,
                    "required_quantity": required_quantity,
                    "status": status,
                },
                "error": "Work order number must be unique.",
            },
            status_code=400,
        )

    return RedirectResponse(url="/", status_code=303)


@app.post("/work-orders/{work_order_id}/delete")
async def work_order_delete(
    work_order_id: int,
    request: Request,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    wo = db.query(WorkOrder).options(joinedload(WorkOrder.material)).filter(WorkOrder.id == work_order_id).first()
    if not wo:
        return RedirectResponse(url="/", status_code=303)

    try:
        was_open = wo.status in OPEN_STATUSES
        if was_open and wo.material is not None:
            unreserve_for_work_order(db, work_order=wo, material=wo.material, created_by="operator")
            db.flush()

        db.query(InventoryTransaction).filter(InventoryTransaction.work_order_id == wo.id).update(
            {InventoryTransaction.work_order_id: None},
            synchronize_session=False,
        )
        db.query(JobConsumption).filter(JobConsumption.work_order_id == wo.id).delete(
            synchronize_session=False
        )

        db.delete(wo)
        db.flush()
        if was_open:
            _compact_open_priorities(db)
        db.commit()
    except IntegrityError:
        db.rollback()
        work_orders = (
            db.query(WorkOrder)
            .options(joinedload(WorkOrder.material))
            .order_by(WorkOrder.id.asc())
            .all()
        )
        return render_template(
            request,
            "work_orders.html",
            {
                "work_orders": work_orders,
                "error": "Work order could not be deleted because related records are still linked.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/", status_code=303)


@app.post("/work-orders/{work_order_id}/start")
async def work_order_start(
    work_order_id: int,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    wo = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
    if not wo:
        return RedirectResponse(url="/", status_code=303)
    if wo.status == "pending":
        wo.status = "in_progress"
        if not wo.started_at:
            wo.started_at = func.now()
        db.commit()
    return RedirectResponse(url="/", status_code=303)


@app.post("/work-orders/{work_order_id}/cancel")
async def work_order_cancel(
    work_order_id: int,
    request: Request,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    wo = db.query(WorkOrder).options(joinedload(WorkOrder.material)).filter(WorkOrder.id == work_order_id).first()
    if not wo:
        return RedirectResponse(url="/", status_code=303)
    if wo.status in {"completed", "cancelled"}:
        return RedirectResponse(url="/", status_code=303)

    try:
        if wo.material is not None:
            unreserve_for_work_order(db, work_order=wo, material=wo.material, created_by="operator")
        wo.status = "cancelled"
        wo.priority = None
        wo.cancelled_at = func.now()
        db.flush()
        _compact_open_priorities(db)
        db.commit()
    except InventoryError as exc:
        db.rollback()
        work_orders = (
            db.query(WorkOrder)
            .options(joinedload(WorkOrder.material))
            .order_by(WorkOrder.id.asc())
            .all()
        )
        return render_template(
            request,
            "work_orders.html",
            {"work_orders": work_orders, "error": str(exc)},
            status_code=400,
        )
    return RedirectResponse(url="/", status_code=303)


@app.get("/customers", response_class=HTMLResponse)
async def customers_list(
    request: Request,
    error: str | None = None,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    customers = db.query(Customer).order_by(Customer.archived_at.isnot(None).asc(), Customer.name.asc()).all()
    return render_template(request, "customers.html", {"customers": customers, "error": error})


@app.get("/customers/new", response_class=HTMLResponse)
async def customer_new(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    return render_template(
        request,
        "customer_form.html",
        {"title": "New Customer", "action": "/customers/new", "submit_label": "Create", "form": {}, "error": None},
    )


@app.post("/customers/new")
async def customer_create(
    request: Request,
    name: str = Form(...),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    name = parse_required_text(name, "Name")
    c = Customer(name=name)
    db.add(c)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_template(
            request,
            "customer_form.html",
            {
                "title": "New Customer",
                "action": "/customers/new",
                "submit_label": "Create",
                "form": {"name": name},
                "error": "Customer name must be unique.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/customers", status_code=303)


@app.get("/customers/{customer_id}/edit", response_class=HTMLResponse)
async def customer_edit(
    customer_id: int,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    c = db.query(Customer).filter(Customer.id == customer_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Customer not found")
    return render_template(
        request,
        "customer_form.html",
        {
            "title": "Edit Customer",
            "action": f"/customers/{customer_id}/edit",
            "submit_label": "Save",
            "form": c,
            "error": None,
        },
    )


@app.post("/customers/{customer_id}/edit")
async def customer_update(
    customer_id: int,
    request: Request,
    name: str = Form(...),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    name = parse_required_text(name, "Name")
    c = db.query(Customer).filter(Customer.id == customer_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Customer not found")
    c.name = name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_template(
            request,
            "customer_form.html",
            {
                "title": "Edit Customer",
                "action": f"/customers/{customer_id}/edit",
                "submit_label": "Save",
                "form": {"name": name},
                "error": "Customer name must be unique.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/customers", status_code=303)


@app.post("/customers/{customer_id}/archive")
async def customer_archive(
    customer_id: int,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    c = db.query(Customer).filter(Customer.id == customer_id).first()
    if not c:
        return RedirectResponse(url="/customers", status_code=303)
    if not c.archived_at:
        c.archived_at = func.now()
        db.commit()
    return RedirectResponse(url="/customers", status_code=303)


@app.post("/customers/{customer_id}/unarchive")
async def customer_unarchive(
    customer_id: int,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    c = db.query(Customer).filter(Customer.id == customer_id).first()
    if not c:
        return RedirectResponse(url="/customers", status_code=303)
    if c.archived_at:
        c.archived_at = None
        db.commit()
    return RedirectResponse(url="/customers", status_code=303)


def get_low_stock_materials(db: Session) -> list[dict]:
    """Materials at or below reorder threshold, with a suggested reorder quantity."""
    materials = db.query(Material).order_by(Material.code.asc()).all()
    low = []
    for m in materials:
        available = m.available_quantity
        threshold = float(m.reorder_threshold or 0)
        if available <= threshold:
            target = max(threshold * 2, 1.0)
            suggested = math.ceil(max(target - available, 0))
            low.append({"material": m, "available": available, "suggested_order": suggested})
    return low


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    customer_id: int | None = None,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    customers = db.query(Customer).order_by(Customer.name.asc()).all()

    status_counts = dict(
        db.query(WorkOrder.status, func.count(WorkOrder.id)).group_by(WorkOrder.status).all()
    )
    kpis = {
        "pending": status_counts.get("pending", 0),
        "in_progress": status_counts.get("in_progress", 0),
        "completed": status_counts.get("completed", 0),
        "cancelled": status_counts.get("cancelled", 0),
    }
    low_stock = get_low_stock_materials(db)

    q = db.query(WorkOrder).options(joinedload(WorkOrder.material)).order_by(WorkOrder.created_at.desc(), WorkOrder.id.desc())
    if customer_id is not None:
        q = q.filter(WorkOrder.customer_id == customer_id)
    work_orders = q.limit(1000).all()
    work_order_ids = [wo.id for wo in work_orders]

    consumptions_by_wo: dict[int, JobConsumption] = {}
    if work_order_ids:
        consumptions = db.query(JobConsumption).filter(JobConsumption.work_order_id.in_(work_order_ids)).all()
        consumptions_by_wo = {c.work_order_id: c for c in consumptions}

    rows = [(wo, consumptions_by_wo.get(wo.id)) for wo in work_orders]

    totals = {"bars_used": 0.0, "net_consumed": 0.0, "scrap": 0.0, "leftover": 0.0}
    for _, cons in rows:
        if not cons:
            continue
        totals["bars_used"] += float(cons.bars_used or 0)
        totals["net_consumed"] += float(cons.net_consumed_quantity or 0)
        totals["scrap"] += float(cons.scrap_quantity or 0)
        totals["leftover"] += float(cons.leftover_quantity or 0)

    return render_template(
        request,
        "dashboard.html",
        {
            "customers": customers,
            "selected_customer_id": customer_id,
            "rows": rows,
            "totals": totals,
            "kpis": kpis,
            "low_stock": low_stock,
        },
    )


@app.get("/imports/lst", response_class=HTMLResponse)
async def import_lst(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    return render_template(request, "import_lst.html", {"error": None})


@app.post("/imports/lst/parse", response_class=HTMLResponse)
async def import_lst_parse(
    request: Request,
    files: list[UploadFile] = File(...),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    rows = []
    if len(files) > MAX_LST_FILES:
        return render_template(
            request,
            "import_lst.html",
            {"error": f"Import is limited to {MAX_LST_FILES} .lst files at a time."},
            status_code=400,
        )

    for f in files:
        if not f.filename or not f.filename.lower().endswith(".lst"):
            continue
        raw = await f.read(MAX_LST_FILE_BYTES + 1)
        if len(raw) > MAX_LST_FILE_BYTES:
            return render_template(
                request,
                "import_lst.html",
                {"error": f"{f.filename} exceeds the {MAX_LST_FILE_BYTES // (1024 * 1024)} MB upload limit."},
                status_code=400,
            )
        text = raw.decode("utf-8-sig", errors="replace")
        # Normalize upload filename -> stable identifier (no folders, no extension, no leading counters).
        raw_name = f.filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        file_base = raw_name.rsplit(".", 1)[0].strip()
        file_base = re.sub(r"^[0-9]+\s+", "", file_base)  # drop prefixes like "1 "
        file_base = file_base.replace("_", "-")
        rows.append(parse_lst(file_name=file_base, text=text))
        if len(rows) > MAX_IMPORT_ROWS:
            return render_template(
                request,
                "import_lst.html",
                {"error": f"Import is limited to {MAX_IMPORT_ROWS} work-order rows at a time."},
                status_code=400,
            )

    if not rows:
        return render_template(request, "import_lst.html", {"error": "No .lst files were provided."}, status_code=400)

    customers = db.query(Customer).filter(Customer.archived_at.is_(None)).order_by(Customer.name.asc()).all()
    materials = db.query(Material).order_by(Material.code.asc()).all()
    return render_template(
        request,
        "import_lst_review.html",
        {"rows": rows, "customers": customers, "materials": materials, "error": None},
    )


@app.post("/imports/lst/commit")
async def import_lst_commit(
    request: Request,
    row_count: int = Form(...),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    row_count = parse_int(row_count, "Import row count", minimum=1)
    if row_count > MAX_IMPORT_ROWS:
        raise HTTPException(status_code=400, detail=f"Import is limited to {MAX_IMPORT_ROWS} rows at a time.")

    form = await request.form()
    created = 0

    customers_by_id = {c.id: c for c in db.query(Customer).filter(Customer.archived_at.is_(None)).all()}
    materials_by_id = {m.id: m for m in db.query(Material).all()}

    # Collect all submitted work order numbers (non-draft) and check for existing duplicates upfront
    submitted_numbers = []
    seen_submitted_numbers = set()
    duplicate_submitted_numbers = []
    for i in range(row_count):
        val = str(form.get(f"work_order_number_{i}") or "").strip()
        if val:
            if val in seen_submitted_numbers:
                duplicate_submitted_numbers.append(val)
            seen_submitted_numbers.add(val)
            submitted_numbers.append((i, val))

    if duplicate_submitted_numbers:
        duplicates = ", ".join(sorted(set(duplicate_submitted_numbers)))
        raise HTTPException(
            status_code=400,
            detail=f"Duplicate work order number(s) in import: {duplicates}. Edit the number(s) before importing.",
        )

    if submitted_numbers:
        existing = {
            wo.work_order_number
            for wo in db.query(WorkOrder.work_order_number)
            .filter(WorkOrder.work_order_number.in_([v for _, v in submitted_numbers]))
            .all()
        }
        duplicates = [v for _, v in submitted_numbers if v in existing]
        if duplicates:
            raise HTTPException(
                status_code=400,
                detail=f"Work order number(s) already exist: {', '.join(duplicates)}. Edit the number(s) before importing.",
            )

    for i in range(row_count):
        file_name = str(form.get(f"file_name_{i}") or "").strip()
        wo_num_raw = str(form.get(f"work_order_number_{i}") or "").strip()
        work_order_number = wo_num_raw or f"DRAFT-{uuid.uuid4().hex[:8].upper()}"
        customer_id_raw = str(form.get(f"customer_id_{i}") or "").strip()
        material_id_raw = str(form.get(f"material_id_{i}") or "").strip()
        required_pieces = parse_int(form.get(f"required_pieces_{i}") or 1, "Required pieces", minimum=1)
        cut_length_mm = parse_int(form.get(f"cut_length_mm_{i}") or 0, "Cut length", minimum=1)
        dimensions = str(form.get(f"dimensions_{i}") or "").strip()
        product_raw = str(form.get(f"product_{i}") or "").strip()
        if not product_raw and dimensions:
            product_raw = dimensions
        product = parse_required_text(product_raw, "Product")
        part = parse_required_text(str(form.get(f"part_{i}") or ""), "Part")

        try:
            customer_id = int(customer_id_raw) if customer_id_raw else None
        except ValueError:
            customer_id = None
        try:
            material_id = int(material_id_raw) if material_id_raw else None
        except ValueError:
            material_id = None

        customer = customers_by_id.get(customer_id) if customer_id is not None else None
        if customer_id is not None and not customer:
            raise HTTPException(status_code=400, detail="Invalid customer selection.")
        if material_id is None:
            raise HTTPException(status_code=400, detail=f"Material is required for import row {i + 1}.")
        material = materials_by_id.get(material_id)
        if not material:
            raise HTTPException(status_code=400, detail="Invalid material selection.")

        cutting_time_seconds_raw = str(form.get(f"cutting_time_seconds_{i}") or "").strip()
        cutting_time_seconds = None
        if cutting_time_seconds_raw:
            try:
                cutting_time_seconds = int(cutting_time_seconds_raw)
            except ValueError:
                cutting_time_seconds = None

        required_quantity = calculate_required_bars(material, required_pieces, cut_length_mm)

        wo = WorkOrder(
            work_order_number=work_order_number,
            customer=customer.name if customer else None,
            customer_id=customer.id if customer else None,
            product=product,
            part=part,
            program=None,
            required_pieces=required_pieces,
            cut_length_mm=cut_length_mm,
            required_quantity=required_quantity,
            status="pending",
            priority=None,
            cutting_time_seconds=cutting_time_seconds,
            source_filename=file_name or None,
            material_id=material.id,
        )
        db.add(wo)
        db.flush()
        _reorder_open_priorities(db, work_order_id=wo.id, new_priority=None)
        reserve_for_work_order(db, work_order=wo, material=material, created_by="operator")
        created += 1

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        msg = str(exc.orig) if exc.orig else str(exc)
        if "work_order_number" in msg:
            raise HTTPException(status_code=400, detail="One or more work order numbers already exist. Check and fix them before importing.") from exc
        raise HTTPException(status_code=400, detail=f"Import failed: {msg}") from exc

    return RedirectResponse(url="/", status_code=303)

@app.post("/work-orders/{work_order_id}/complete", response_class=HTMLResponse)
async def complete_job(
    work_order_id: int,
    request: Request,
    bars_used: float = Form(...),
    scrap_length_mm: int = Form(0),
    leftover_length_mm: int = Form(0),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    bars_used = parse_float(bars_used, "Bars used", minimum=0.01)
    scrap_length_mm = parse_int(scrap_length_mm, "Scrap length", minimum=0)
    leftover_length_mm = parse_int(leftover_length_mm, "Reusable remnant length", minimum=0)
    work_order = (
        db.query(WorkOrder)
        .options(joinedload(WorkOrder.material))
        .filter(WorkOrder.id == work_order_id)
        .first()
    )
    if not work_order:
        raise HTTPException(status_code=404, detail="Work order not found")

    try:
        complete_work_order(
            db=db,
            work_order=work_order,
            actual_quantity=bars_used,
            scrap_quantity=float(scrap_length_mm),
            leftover_quantity=float(leftover_length_mm),
            created_by="operator",
        )
    except CompletionError as exc:
        db.rollback()
        recent_transactions = (
            db.query(InventoryTransaction)
            .filter(InventoryTransaction.work_order_id == work_order_id)
            .order_by(InventoryTransaction.created_at.desc())
            .limit(50)
            .all()
        )
        return render_template(
            request,
            "job_detail.html",
            {
                "work_order": work_order,
                "transactions": recent_transactions,
                "error": str(exc),
            },
            status_code=400,
        )

    work_order.priority = None
    _compact_open_priorities(db)
    db.commit()
    return RedirectResponse(url="/", status_code=303)


@app.get("/materials", response_class=HTMLResponse)
async def materials_list(
    request: Request,
    error: str | None = None,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    materials = db.query(Material).order_by(Material.code.asc()).all()
    return render_template(request, "materials.html", {"materials": materials, "error": error})


@app.get("/materials/new", response_class=HTMLResponse)
async def material_new(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    return render_template(
        request,
        "material_form.html",
        {
            "title": "New Material",
            "action": "/materials/new",
            "submit_label": "Create",
            "form": {},
            "require_reason": False,
            "error": None,
        },
    )


@app.post("/materials/new")
async def material_create(
    request: Request,
    code: str = Form(...),
    description: str = Form(...),
    dimensions: str = Form(...),
    standard_length_mm: int = Form(...),
    stock_quantity: float = Form(0),
    reserved_quantity: float = Form(0),
    reorder_threshold: float = Form(0),
    location: str = Form(""),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    code = parse_required_text(code, "Code")
    description = parse_required_text(description, "Description")
    dimensions = parse_required_text(dimensions, "Dimensions")
    standard_length_mm = parse_int(standard_length_mm, "Standard length", minimum=1)
    stock_quantity = parse_float(stock_quantity, "Stock quantity", minimum=0.0)
    reserved_quantity = parse_float(reserved_quantity, "Reserved quantity", minimum=0.0)
    reorder_threshold = parse_float(reorder_threshold, "Reorder threshold", minimum=0.0)
    location = location.strip()
    if reserved_quantity > stock_quantity:
        return render_template(
            request,
            "material_form.html",
            {
                "title": "New Material",
                "action": "/materials/new",
                "submit_label": "Create",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "error": "Reserved quantity cannot exceed stock quantity.",
            },
            status_code=400,
        )
    m = Material(
        code=code,
        description=description,
        dimensions=dimensions,
        standard_length_mm=standard_length_mm,
        stock_quantity=stock_quantity,
        reserved_quantity=reserved_quantity,
        reorder_threshold=reorder_threshold,
        location=location or None,
    )
    db.add(m)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_template(
            request,
            "material_form.html",
            {
                "title": "New Material",
                "action": "/materials/new",
                "submit_label": "Create",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "error": "Material code must be unique.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/materials", status_code=303)


@app.get("/materials/{material_id}/edit", response_class=HTMLResponse)
async def material_edit(
    material_id: int,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    m = db.query(Material).filter(Material.id == material_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Material not found")
    return render_template(
        request,
        "material_form.html",
        {
            "title": "Edit Material",
            "action": f"/materials/{material_id}/edit",
            "submit_label": "Save",
            "form": m,
            "require_reason": True,
            "error": None,
        },
    )


@app.post("/materials/{material_id}/edit")
async def material_update(
    material_id: int,
    request: Request,
    code: str = Form(...),
    description: str = Form(...),
    dimensions: str = Form(...),
    standard_length_mm: int = Form(...),
    stock_quantity: float = Form(0),
    reserved_quantity: float = Form(0),
    reorder_threshold: float = Form(0),
    location: str = Form(""),
    reason: str = Form(""),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    code = parse_required_text(code, "Code")
    description = parse_required_text(description, "Description")
    dimensions = parse_required_text(dimensions, "Dimensions")
    standard_length_mm = parse_int(standard_length_mm, "Standard length", minimum=1)
    stock_quantity = parse_float(stock_quantity, "Stock quantity", minimum=0.0)
    reserved_quantity = parse_float(reserved_quantity, "Reserved quantity", minimum=0.0)
    reorder_threshold = parse_float(reorder_threshold, "Reorder threshold", minimum=0.0)
    location = location.strip()
    reason = reason.strip()
    m = db.query(Material).filter(Material.id == material_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Material not found")

    old_stock = float(m.stock_quantity or 0)
    old_reserved = float(m.reserved_quantity or 0)
    new_stock = stock_quantity
    new_reserved = reserved_quantity

    m.code = code
    m.description = description
    m.dimensions = dimensions
    m.standard_length_mm = standard_length_mm
    m.stock_quantity = new_stock
    m.reserved_quantity = new_reserved
    m.reorder_threshold = reorder_threshold
    m.location = location or None

    stock_delta = new_stock - old_stock
    reserved_delta = new_reserved - old_reserved
    if new_reserved > new_stock:
        return render_template(
            request,
            "material_form.html",
            {
                "title": "Edit Material",
                "action": f"/materials/{material_id}/edit",
                "submit_label": "Save",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "require_reason": True,
                "error": "Reserved quantity cannot exceed stock quantity.",
            },
            status_code=400,
        )
    if (abs(stock_delta) > 0 or abs(reserved_delta) > 0) and not reason:
        return render_template(
            request,
            "material_form.html",
            {
                "title": "Edit Material",
                "action": f"/materials/{material_id}/edit",
                "submit_label": "Save",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "require_reason": True,
                "error": "Reason is required when changing stock or reserved quantities.",
            },
            status_code=400,
        )

    if abs(stock_delta) > 0:
        log_transaction(
            db,
            material_id=m.id,
            work_order_id=None,
            change_amount=stock_delta,
            transaction_type="adjust",
            reason=reason or "Material edit",
            created_by="operator",
        )
    if abs(reserved_delta) > 0:
        log_transaction(
            db,
            material_id=m.id,
            work_order_id=None,
            change_amount=reserved_delta,
            transaction_type="reserve" if reserved_delta >= 0 else "unreserve",
            reason=reason or "Material edit",
            created_by="operator",
        )

    try:
        db.commit()
    except InventoryError as exc:
        db.rollback()
        return render_template(
            request,
            "material_form.html",
            {
                "title": "Edit Material",
                "action": f"/materials/{material_id}/edit",
                "submit_label": "Save",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "require_reason": True,
                "error": str(exc),
            },
            status_code=400,
        )
    except IntegrityError:
        db.rollback()
        return render_template(
            request,
            "material_form.html",
            {
                "title": "Edit Material",
                "action": f"/materials/{material_id}/edit",
                "submit_label": "Save",
                "form": {
                    "code": code,
                    "description": description,
                    "dimensions": dimensions,
                    "standard_length_mm": standard_length_mm,
                    "stock_quantity": stock_quantity,
                    "reserved_quantity": reserved_quantity,
                    "reorder_threshold": reorder_threshold,
                    "location": location,
                },
                "require_reason": True,
                "error": "Material code must be unique.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/materials", status_code=303)


@app.post("/materials/{material_id}/delete")
async def material_delete(
    material_id: int,
    request: Request,
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    m = db.query(Material).filter(Material.id == material_id).first()
    if not m:
        return RedirectResponse(url="/materials", status_code=303)
    db.delete(m)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        return render_template(
            request,
            "materials.html",
            {
                "materials": materials,
                "error": "Material could not be deleted because work orders or transactions still reference it.",
            },
            status_code=400,
        )
    return RedirectResponse(url="/materials", status_code=303)


@app.get("/inventory", response_class=HTMLResponse)
async def inventory(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    materials = db.query(Material).order_by(Material.code.asc()).all()
    low_stock = get_low_stock_materials(db)
    return render_template(
        request,
        "inventory.html",
        {"materials": materials, "low_stock": low_stock, "error": None},
    )


def _csv_response(filename: str, header: list[str], rows: list[list]) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/inventory/export.csv")
async def inventory_export(
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    materials = db.query(Material).order_by(Material.code.asc()).all()
    rows = [
        [
            m.code,
            m.description,
            m.dimensions,
            m.standard_length_mm,
            f"{float(m.stock_quantity or 0):.2f}",
            f"{float(m.reserved_quantity or 0):.2f}",
            f"{m.available_quantity:.2f}",
            f"{float(m.reorder_threshold or 0):.2f}",
            m.location or "",
        ]
        for m in materials
    ]
    header = [
        "code", "description", "dimensions", "standard_length_mm",
        "stock_bars", "reserved_bars", "available_bars", "reorder_threshold", "location",
    ]
    return _csv_response("inventory.csv", header, rows)


@app.get("/transactions/export.csv")
async def transactions_export(
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    rows_q = (
        db.query(InventoryTransaction, Material, WorkOrder)
        .join(Material, Material.id == InventoryTransaction.material_id)
        .outerjoin(WorkOrder, WorkOrder.id == InventoryTransaction.work_order_id)
        .order_by(InventoryTransaction.created_at.desc())
        .limit(5000)
        .all()
    )
    rows = [
        [
            tx.created_at,
            material.code,
            wo.work_order_number if wo else "",
            tx.transaction_type,
            f"{float(tx.change_amount or 0):.2f}",
            tx.reason or "",
            tx.created_by or "",
        ]
        for tx, material, wo in rows_q
    ]
    header = ["created_at", "material_code", "work_order", "type", "change_bars", "reason", "created_by"]
    return _csv_response("transactions.csv", header, rows)


@app.post("/inventory/adjust", response_class=HTMLResponse)
async def inventory_adjust(
    request: Request,
    material_id: int = Form(...),
    delta: float = Form(...),
    reason: str = Form(...),
    _: None = Depends(require_form_auth),
    db: Session = Depends(get_db),
):
    delta = parse_float(delta, "Stock change")
    reason = parse_required_text(reason, "Reason")
    material = db.query(Material).filter(Material.id == material_id).first()
    if not material:
        raise HTTPException(status_code=404, detail="Material not found")

    try:
        adjust_stock(db, material=material, delta=delta, reason=reason, created_by="operator")
        db.commit()
    except InventoryError as exc:
        db.rollback()
        materials = db.query(Material).order_by(Material.code.asc()).all()
        return render_template(
            request,
            "inventory.html",
            {"materials": materials, "error": str(exc)},
            status_code=400,
        )
    return RedirectResponse(url="/inventory", status_code=303)


@app.get("/materials/{material_id}/transactions", response_class=HTMLResponse)
async def material_transactions(
    material_id: int,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    material = db.query(Material).filter(Material.id == material_id).first()
    if not material:
        raise HTTPException(status_code=404, detail="Material not found")
    txs = (
        db.query(InventoryTransaction)
        .filter(InventoryTransaction.material_id == material_id)
        .order_by(InventoryTransaction.created_at.desc())
        .limit(200)
        .all()
    )
    work_order_ids = sorted({tx.work_order_id for tx in txs if tx.work_order_id})
    work_orders = []
    if work_order_ids:
        work_orders = db.query(WorkOrder).filter(WorkOrder.id.in_(work_order_ids)).all()
    work_orders_by_id = {wo.id: wo for wo in work_orders}
    return render_template(
        request,
        "material_transactions.html",
        {
            "material": material,
            "transactions": txs,
            "work_orders_by_id": work_orders_by_id,
        },
    )


@app.get("/transactions", response_class=HTMLResponse)
async def transactions(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    require_authenticated_user(credentials, db)
    rows = (
        db.query(InventoryTransaction, Material, WorkOrder)
        .join(Material, Material.id == InventoryTransaction.material_id)
        .outerjoin(WorkOrder, WorkOrder.id == InventoryTransaction.work_order_id)
        .order_by(InventoryTransaction.created_at.desc())
        .limit(500)
        .all()
    )
    return render_template(request, "transactions.html", {"rows": rows})


def seed_data() -> None:
    db = SessionLocal()
    try:
        if db.query(Material).count() > 0:
            return

        materials = [
            Material(
                code="RHS-40x40x3",
                description="Square pipe RHS",
                dimensions="40.0 x 40.0 x 3.0",
                standard_length_mm=6000,
                stock_quantity=18,
                reserved_quantity=0,
                reorder_threshold=4,
                location="A1",
            ),
            Material(
                code="ST-60x40x2",
                description="Rectangular tube ST",
                dimensions="60.0 x 40.0 x 2.0",
                standard_length_mm=6000,
                stock_quantity=12,
                reserved_quantity=0,
                reorder_threshold=3,
                location="A2",
            ),
            Material(
                code="ROUND-48.3x4",
                description="Round tube",
                dimensions="48.3 x 4.0",
                standard_length_mm=6000,
                stock_quantity=9,
                reserved_quantity=0,
                reorder_threshold=2,
                location="B1",
            ),
        ]
        db.add_all(materials)
        db.commit()

        if db.query(Customer).count() == 0:
            db.add_all(
                [
                    Customer(name="Acme Furniture Oy"),
                    Customer(name="Nordic Steel Works"),
                    Customer(name="BuildRight Ltd"),
                ]
            )
            db.commit()

        saved = {m.code: m for m in db.query(Material).all()}

        orders = [
            WorkOrder(
                work_order_number="614905",
                customer="Acme Furniture Oy",
                product="Desk frame connector tube",
                part="Tube 48.3x4",
                program="92181401",
                required_pieces=4,
                cut_length_mm=2800,
                required_quantity=1.8667,
                status="pending",
                material_id=saved["ROUND-48.3x4"].id,
            ),
            WorkOrder(
                work_order_number="616010",
                customer="Nordic Steel Works",
                product="Horizontal support tube 4250",
                part="Tube",
                program="74721401",
                required_pieces=14,
                cut_length_mm=4250,
                required_quantity=9.9167,
                status="in_progress",
                material_id=saved["RHS-40x40x3"].id,
            ),
            WorkOrder(
                work_order_number="615421",
                customer="BuildRight Ltd",
                product="Portable foot",
                part="Vertical tube",
                program="88770401",
                required_pieces=6,
                cut_length_mm=2400,
                required_quantity=2.4,
                status="pending",
                material_id=saved["ST-60x40x2"].id,
            ),
        ]
        db.add_all(orders)
        db.flush()

        # Reserve for open orders so available stock is meaningful from day 1.
        for wo in orders:
            reserve_for_work_order(db, work_order=wo, material=wo.material, created_by="system")

        db.commit()
    finally:
        db.close()
