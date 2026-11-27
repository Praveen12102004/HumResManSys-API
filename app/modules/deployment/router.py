from datetime import date, time
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord
from app.modules.clients.models import Client
from app.modules.deployment.models import (
    Deployment,
    ManpowerRequirement,
    Shift,
    ShiftAssignment,
    ShiftSwapRequest,
)
from app.modules.employees.models import Employee
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log

router = APIRouter(prefix="/deployment", tags=["Deployment & Shifts"])


class ShiftCreate(BaseModel):
    worksite_id: UUID | None = None
    name: str
    shift_type: str = "day"
    start_time: time
    end_time: time
    crosses_midnight: bool = False
    grace_period_minutes: int = 15
    break_minutes: int = 30
    min_rest_hours: int = 10


class ShiftResponse(ShiftCreate):
    id: UUID


class RequirementCreate(BaseModel):
    client_id: UUID
    worksite_id: UUID
    shift_id: UUID | None = None
    role_title: str
    skill_category: str
    required_count: int
    budget_per_head: Decimal = Decimal("0.00")
    start_date: date
    end_date: date | None = None


class RequirementResponse(RequirementCreate):
    id: UUID
    status: str
    assigned_count: int = 0
    vacancies: int = 0


class DeploymentCreate(BaseModel):
    employee_id: UUID
    client_id: UUID
    worksite_id: UUID
    shift_id: UUID | None = None
    requirement_id: UUID | None = None
    role_title: str
    deployment_type: str = "permanent"
    start_date: date
    end_date: date | None = None


class DeploymentResponse(DeploymentCreate):
    id: UUID
    status: str
    employee_name: str | None = None
    client_name: str | None = None
    worksite_name: str | None = None


class ShiftAssignmentCreate(BaseModel):
    employee_id: UUID
    worksite_id: UUID
    shift_id: UUID
    assignment_date: date


class ShiftSwapCreate(BaseModel):
    requester_employee_id: UUID
    target_employee_id: UUID
    swap_date: date
    reason: str | None = None


@router.get("/shifts", response_model=list[ShiftResponse])
async def list_shifts(
    worksite_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Shift).where(Shift.organization_id == current_user.organization_id)
    if worksite_id:
        q = q.where(Shift.worksite_id == worksite_id)
    rows = (await db.execute(q.order_by(Shift.start_time))).scalars().all()
    return [
        ShiftResponse(
            id=s.id,
            worksite_id=s.worksite_id,
            name=s.name,
            shift_type=s.shift_type,
            start_time=s.start_time,
            end_time=s.end_time,
            crosses_midnight=s.crosses_midnight,
            grace_period_minutes=s.grace_period_minutes,
            break_minutes=s.break_minutes,
            min_rest_hours=s.min_rest_hours,
        )
        for s in rows
    ]


@router.post("/shifts", response_model=ShiftResponse, status_code=201)
async def create_shift(
    payload: ShiftCreate,
    current_user: CurrentUser = Depends(require_permissions("shifts:manage")),
    db: AsyncSession = Depends(get_db),
):
    s = Shift(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(s)
    await db.flush()
    return ShiftResponse(id=s.id, **payload.model_dump())


@router.get("/requirements", response_model=list[RequirementResponse])
async def list_requirements(
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(ManpowerRequirement).where(ManpowerRequirement.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(ManpowerRequirement.client_id == current_user.client_id)
    rows = (await db.execute(q)).scalars().all()
    result: list[RequirementResponse] = []
    for r in rows:
        assigned = (
            await db.execute(
                select(func.count())
                .select_from(Deployment)
                .where(
                    Deployment.organization_id == current_user.organization_id,
                    Deployment.worksite_id == r.worksite_id,
                    Deployment.status == "active",
                )
            )
        ).scalar_one()
        result.append(
            RequirementResponse(
                id=r.id,
                client_id=r.client_id,
                worksite_id=r.worksite_id,
                shift_id=r.shift_id,
                role_title=r.role_title,
                skill_category=r.skill_category,
                required_count=r.required_count,
                budget_per_head=r.budget_per_head,
                start_date=r.start_date,
                end_date=r.end_date,
                status=r.status,
                assigned_count=assigned,
                vacancies=max(0, r.required_count - assigned),
            )
        )
    return result


@router.post("/requirements", response_model=RequirementResponse, status_code=201)
async def create_requirement(
    payload: RequirementCreate,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    req = ManpowerRequirement(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(req)
    await db.flush()
    return RequirementResponse(id=req.id, **payload.model_dump(), status=req.status, assigned_count=0, vacancies=req.required_count)


@router.get("", response_model=list[DeploymentResponse])
async def list_deployments(
    client_id: UUID | None = None,
    worksite_id: UUID | None = None,
    status: str | None = "active",
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Deployment).where(Deployment.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(Deployment.client_id == current_user.client_id)
    elif client_id:
        q = q.where(Deployment.client_id == client_id)
    if worksite_id:
        q = q.where(Deployment.worksite_id == worksite_id)
    if status:
        q = q.where(Deployment.status == status)

    rows = (await db.execute(q.order_by(Deployment.start_date.desc()))).scalars().all()
    emps = {e.id: e.full_name for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}

    return [
        DeploymentResponse(
            id=d.id,
            employee_id=d.employee_id,
            client_id=d.client_id,
            worksite_id=d.worksite_id,
            shift_id=d.shift_id,
            requirement_id=d.requirement_id,
            role_title=d.role_title,
            deployment_type=d.deployment_type,
            start_date=d.start_date,
            end_date=d.end_date,
            status=d.status,
            employee_name=emps.get(d.employee_id),
            client_name=clients.get(d.client_id),
            worksite_name=sites.get(d.worksite_id),
        )
        for d in rows
    ]


@router.post("", response_model=DeploymentResponse, status_code=201)
async def assign_deployment(
    payload: DeploymentCreate,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == payload.employee_id,
                Employee.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")

    # End existing active permanent deployments if transferring
    active_deps = (
        await db.execute(
            select(Deployment).where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.employee_id == payload.employee_id,
                Deployment.status == "active",
            )
        )
    ).scalars().all()
    for prev in active_deps:
        if prev.worksite_id == payload.worksite_id and prev.shift_id == payload.shift_id:
            raise BusinessRuleError("Employee is already actively deployed to this worksite and shift")
        prev.status = "transferred"
        prev.end_date = payload.start_date

    dep = Deployment(
        organization_id=current_user.organization_id,
        approved_by_user_id=current_user.id,
        **payload.model_dump(),
    )
    db.add(dep)
    emp.current_client_id = payload.client_id
    emp.current_worksite_id = payload.worksite_id
    emp.status = "assigned"
    await db.flush()

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="deployment.assigned",
        entity_type="deployment",
        entity_id=str(dep.id),
        new_value={"employee_id": str(emp.id), "worksite_id": str(payload.worksite_id)},
    )
    return DeploymentResponse(id=dep.id, **payload.model_dump(), status=dep.status, employee_name=emp.full_name)


@router.get("/site-capacity-status", response_model=list[dict])
async def site_capacity_status(
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    """Real-time site manpower availability: required vs assigned vs present vs absent vs vacant."""
    q = select(Worksite).where(Worksite.organization_id == current_user.organization_id, Worksite.deleted_at.is_(None))
    if current_user.client_id:
        q = q.where(Worksite.client_id == current_user.client_id)
    sites = (await db.execute(q)).scalars().all()

    today = date.today()
    out: list[dict] = []
    for site in sites:
        assigned = (
            await db.execute(
                select(func.count())
                .select_from(Deployment)
                .where(
                    Deployment.organization_id == current_user.organization_id,
                    Deployment.worksite_id == site.id,
                    Deployment.status == "active",
                )
            )
        ).scalar_one()
        present = (
            await db.execute(
                select(func.count())
                .select_from(AttendanceRecord)
                .where(
                    AttendanceRecord.organization_id == current_user.organization_id,
                    AttendanceRecord.worksite_id == site.id,
                    AttendanceRecord.attendance_date == today,
                    AttendanceRecord.status.in_(["present", "late"]),
                )
            )
        ).scalar_one()
        out.append(
            {
                "worksite_id": str(site.id),
                "site_code": site.site_code,
                "worksite_name": site.name,
                "required": site.required_headcount,
                "assigned": assigned,
                "present_today": present,
                "vacant": max(0, site.required_headcount - assigned),
                "shortage_today": max(0, assigned - present),
            }
        )
    return out


@router.post("/shift-assignments", status_code=201)
async def schedule_shift_assignment(
    payload: ShiftAssignmentCreate,
    current_user: CurrentUser = Depends(require_permissions("shifts:manage")),
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(
            select(ShiftAssignment).where(
                ShiftAssignment.organization_id == current_user.organization_id,
                ShiftAssignment.employee_id == payload.employee_id,
                ShiftAssignment.assignment_date == payload.assignment_date,
                ShiftAssignment.shift_id == payload.shift_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise BusinessRuleError("Employee already scheduled for this shift on this date")
    sa = ShiftAssignment(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(sa)
    await db.flush()
    return {"id": str(sa.id), "status": sa.status}


@router.get("/shift-assignments", response_model=list[dict])
async def list_shift_assignments(
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(ShiftAssignment)
            .where(ShiftAssignment.organization_id == current_user.organization_id)
            .order_by(ShiftAssignment.assignment_date)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "employee_id": str(r.employee_id),
            "worksite_id": str(r.worksite_id),
            "shift_id": str(r.shift_id),
            "assignment_date": r.assignment_date.isoformat(),
            "status": r.status,
        }
        for r in rows
    ]


@router.post("/shift-swaps", status_code=201)
async def request_shift_swap(
    payload: ShiftSwapCreate,
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    req = ShiftSwapRequest(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(req)
    await db.flush()
    return {"id": str(req.id), "status": req.status}
