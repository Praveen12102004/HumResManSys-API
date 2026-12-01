from datetime import date, time, timedelta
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
    Holiday,
    ManpowerRequirement,
    Shift,
    ShiftAssignment,
    ShiftSwapRequest,
)
from app.modules.employees.models import Employee, EmploymentHistory
from app.modules.projects.models import Project
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log

router = APIRouter(prefix="/deployment", tags=["Deployment & Shifts"])


class ShiftCreate(BaseModel):
    worksite_id: UUID | None = None
    project_id: UUID | None = None
    name: str
    shift_type: str = "day"
    start_time: time
    end_time: time
    crosses_midnight: bool = False
    grace_period_minutes: int = 15
    break_minutes: int = 30
    min_rest_hours: int = 10
    weekly_off_days: list[str] = ["Sunday"]


class ShiftResponse(ShiftCreate):
    id: UUID


class HolidayCreate(BaseModel):
    client_id: UUID | None = None
    project_id: UUID | None = None
    worksite_id: UUID | None = None
    holiday_date: date
    name: str
    is_optional: bool = False


class RequirementCreate(BaseModel):
    client_id: UUID
    worksite_id: UUID
    shift_id: UUID | None = None
    role_title: str
    skill_category: str
    required_count: int
    budget_per_head: Decimal = Decimal("0.00")
    request_date: date | None = None
    start_date: date
    end_date: date | None = None
    urgency: str = "medium"
    experience_required_years: Decimal = Decimal("0.0")
    qualifications: str | None = None
    shift_pattern: str | None = None
    weekly_off_policy: str | None = None
    clarification_notes: str | None = None


class RequirementUpdate(BaseModel):
    required_count: int | None = None
    status: str | None = None
    urgency: str | None = None
    clarification_notes: str | None = None
    shift_pattern: str | None = None
    weekly_off_policy: str | None = None


class RequirementResponse(RequirementCreate):
    id: UUID
    status: str
    fulfilled_count: int = 0
    assigned_count: int = 0
    vacancies: int = 0
    client_name: str | None = None
    worksite_name: str | None = None


class DeploymentCreate(BaseModel):
    employee_id: UUID
    client_id: UUID
    worksite_id: UUID
    project_id: UUID | None = None
    shift_id: UUID | None = None
    requirement_id: UUID | None = None
    role_title: str
    deployment_type: str = "permanent"
    start_date: date
    end_date: date | None = None
    planned_release_date: date | None = None
    allow_overlap: bool = False


class DeploymentResponse(BaseModel):
    id: UUID
    employee_id: UUID
    client_id: UUID
    worksite_id: UUID
    project_id: UUID | None = None
    shift_id: UUID | None = None
    requirement_id: UUID | None = None
    role_title: str
    deployment_type: str
    start_date: date
    end_date: date | None = None
    planned_release_date: date | None = None
    actual_release_date: date | None = None
    release_reason: str | None = None
    status: str
    employee_name: str | None = None
    employee_code: str | None = None
    client_name: str | None = None
    worksite_name: str | None = None
    project_name: str | None = None


class ReleaseDeploymentRequest(BaseModel):
    release_date: date
    reason: str


class TransferDeploymentRequest(BaseModel):
    new_client_id: UUID
    new_worksite_id: UUID
    new_project_id: UUID | None = None
    new_shift_id: UUID | None = None
    new_role_title: str | None = None
    effective_date: date
    reason: str | None = None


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
    project_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Shift).where(Shift.organization_id == current_user.organization_id)
    if worksite_id:
        q = q.where(Shift.worksite_id == worksite_id)
    if project_id:
        q = q.where(Shift.project_id == project_id)
    rows = (await db.execute(q.order_by(Shift.start_time))).scalars().all()
    return [
        ShiftResponse(
            id=s.id,
            worksite_id=s.worksite_id,
            project_id=s.project_id,
            name=s.name,
            shift_type=s.shift_type,
            start_time=s.start_time,
            end_time=s.end_time,
            crosses_midnight=s.crosses_midnight,
            grace_period_minutes=s.grace_period_minutes,
            break_minutes=s.break_minutes,
            min_rest_hours=s.min_rest_hours,
            weekly_off_days=s.weekly_off_days or ["Sunday"],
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


@router.get("/holidays", response_model=list[dict])
async def list_holidays(
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Holiday)
            .where(Holiday.organization_id == current_user.organization_id)
            .order_by(Holiday.holiday_date)
        )
    ).scalars().all()
    return [
        {
            "id": str(h.id),
            "holiday_date": h.holiday_date.isoformat(),
            "name": h.name,
            "is_optional": h.is_optional,
            "client_id": str(h.client_id) if h.client_id else None,
            "project_id": str(h.project_id) if h.project_id else None,
        }
        for h in rows
    ]


@router.post("/holidays", status_code=201)
async def create_holiday(
    payload: HolidayCreate,
    current_user: CurrentUser = Depends(require_permissions("shifts:manage")),
    db: AsyncSession = Depends(get_db),
):
    h = Holiday(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(h)
    await db.flush()
    return {"id": str(h.id), "name": h.name, "holiday_date": h.holiday_date.isoformat()}


@router.get("/unscheduled-employees", response_model=list[dict])
async def list_unscheduled_employees(
    current_user: CurrentUser = Depends(require_permissions("shifts:view")),
    db: AsyncSession = Depends(get_db),
):
    """Identify deployed employees who lack a shift assignment on their active deployment."""
    rows = (
        await db.execute(
            select(Deployment, Employee)
            .join(Employee, Employee.id == Deployment.employee_id)
            .where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.status == "active",
                Deployment.shift_id.is_(None),
            )
        )
    ).all()
    return [
        {
            "deployment_id": str(d.id),
            "employee_id": str(e.id),
            "employee_code": e.employee_code,
            "full_name": e.full_name,
            "role_title": d.role_title,
        }
        for d, e in rows
    ]


@router.get("/requirements", response_model=list[RequirementResponse])
async def list_requirements(
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(ManpowerRequirement).where(ManpowerRequirement.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(ManpowerRequirement.client_id == current_user.client_id)
    rows = (await db.execute(q.order_by(ManpowerRequirement.created_at.desc()))).scalars().all()
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}

    result: list[RequirementResponse] = []
    for r in rows:
        assigned = (
            await db.execute(
                select(func.count())
                .select_from(Deployment)
                .where(
                    Deployment.organization_id == current_user.organization_id,
                    (Deployment.requirement_id == r.id)
                    | ((Deployment.requirement_id.is_(None)) & (Deployment.worksite_id == r.worksite_id)),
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
                fulfilled_count=assigned,
                budget_per_head=r.budget_per_head,
                request_date=r.request_date,
                start_date=r.start_date,
                end_date=r.end_date,
                urgency=r.urgency,
                experience_required_years=r.experience_required_years,
                qualifications=r.qualifications,
                shift_pattern=r.shift_pattern,
                weekly_off_policy=r.weekly_off_policy,
                clarification_notes=r.clarification_notes,
                status=r.status,
                assigned_count=assigned,
                vacancies=max(0, r.required_count - assigned),
                client_name=clients.get(r.client_id),
                worksite_name=sites.get(r.worksite_id),
            )
        )
    return result


@router.post("/requirements", response_model=RequirementResponse, status_code=201)
async def create_requirement(
    payload: RequirementCreate,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    if not data.get("request_date"):
        data["request_date"] = date.today()
    req = ManpowerRequirement(organization_id=current_user.organization_id, **data)
    db.add(req)
    await db.flush()
    return RequirementResponse(
        id=req.id,
        **data,
        status=req.status,
        fulfilled_count=0,
        assigned_count=0,
        vacancies=req.required_count,
    )


@router.patch("/requirements/{req_id}", response_model=dict)
async def update_requirement(
    req_id: UUID,
    payload: RequirementUpdate,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    req = (
        await db.execute(
            select(ManpowerRequirement).where(
                ManpowerRequirement.id == req_id,
                ManpowerRequirement.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not req:
        raise NotFoundError("Manpower requirement not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(req, k, v)
    return {"id": str(req.id), "status": req.status, "required_count": req.required_count}


@router.get("/requirements/{req_id}/feasibility", response_model=dict)
async def check_requirement_feasibility(
    req_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    """Assess fulfilment feasibility against available employees, skills & upcoming releases."""
    req = (
        await db.execute(
            select(ManpowerRequirement).where(
                ManpowerRequirement.id == req_id,
                ManpowerRequirement.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not req:
        raise NotFoundError("Manpower requirement not found")

    emps = (
        await db.execute(
            select(Employee).where(
                Employee.organization_id == current_user.organization_id,
                Employee.deleted_at.is_(None),
                Employee.status.in_(["available", "active"]),
            )
        )
    ).scalars().all()

    skill_lower = req.skill_category.lower()
    available_matched = [
        {
            "employee_id": str(e.id),
            "employee_code": e.employee_code,
            "full_name": e.full_name,
            "designation": e.designation,
            "experience_years": float(e.experience_years),
        }
        for e in emps
        if skill_lower in e.skill_category.lower()
        and e.experience_years >= req.experience_required_years
    ]

    releasing_soon = (
        await db.execute(
            select(Deployment, Employee)
            .join(Employee, Employee.id == Deployment.employee_id)
            .where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.status == "active",
                Deployment.planned_release_date.is_not(None),
                Deployment.planned_release_date <= req.start_date + timedelta(days=14),
            )
        )
    ).all()
    upcoming_pool = [
        {
            "employee_id": str(e.id),
            "full_name": e.full_name,
            "planned_release_date": d.planned_release_date.isoformat() if d.planned_release_date else None,
        }
        for d, e in releasing_soon
        if skill_lower in e.skill_category.lower()
    ]

    shortage = max(0, req.required_count - len(available_matched))
    return {
        "requirement_id": str(req.id),
        "role_title": req.role_title,
        "skill_category": req.skill_category,
        "required_count": req.required_count,
        "immediately_available_count": len(available_matched),
        "releasing_soon_count": len(upcoming_pool),
        "recruitment_shortage": shortage,
        "feasible_immediately": shortage == 0,
        "available_candidates": available_matched,
        "upcoming_releases": upcoming_pool,
    }


@router.get("", response_model=list[DeploymentResponse])
async def list_deployments(
    client_id: UUID | None = None,
    worksite_id: UUID | None = None,
    project_id: UUID | None = None,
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
    if project_id:
        q = q.where(Deployment.project_id == project_id)
    if status and status != "all":
        q = q.where(Deployment.status == status)

    rows = (await db.execute(q.order_by(Deployment.start_date.desc()))).scalars().all()
    emps = {e.id: e for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}
    projects = {p.id: p.name for p in (await db.execute(select(Project).where(Project.organization_id == current_user.organization_id))).scalars().all()}

    return [
        DeploymentResponse(
            id=d.id,
            employee_id=d.employee_id,
            client_id=d.client_id,
            worksite_id=d.worksite_id,
            project_id=d.project_id,
            shift_id=d.shift_id,
            requirement_id=d.requirement_id,
            role_title=d.role_title,
            deployment_type=d.deployment_type,
            start_date=d.start_date,
            end_date=d.end_date,
            planned_release_date=d.planned_release_date,
            actual_release_date=d.actual_release_date,
            release_reason=d.release_reason,
            status=d.status,
            employee_name=emps[d.employee_id].full_name if d.employee_id in emps else None,
            employee_code=emps[d.employee_id].employee_code if d.employee_id in emps else None,
            client_name=clients.get(d.client_id),
            worksite_name=sites.get(d.worksite_id),
            project_name=projects.get(d.project_id) if d.project_id else None,
        )
        for d in rows
    ]


@router.get("/history", response_model=list[DeploymentResponse])
async def deployment_history(
    employee_id: UUID | None = None,
    project_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    return await list_deployments(
        project_id=project_id,
        status="all",
        current_user=current_user,
        db=db,
    )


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

    active_deps = (
        await db.execute(
            select(Deployment).where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.employee_id == payload.employee_id,
                Deployment.status == "active",
            )
        )
    ).scalars().all()

    # Double-allocation protection unless explicit overlap allowed
    if active_deps and not payload.allow_overlap:
        for prev in active_deps:
            prev_end = prev.end_date or prev.planned_release_date
            if prev_end is None or prev_end >= payload.start_date:
                raise BusinessRuleError(
                    "Employee already has an active overlapping deployment. Release or transfer the existing deployment first."
                )

    data = payload.model_dump(exclude={"allow_overlap"})
    dep = Deployment(
        organization_id=current_user.organization_id,
        approved_by_user_id=current_user.id,
        **data,
    )
    db.add(dep)
    emp.current_client_id = payload.client_id
    emp.current_worksite_id = payload.worksite_id
    emp.status = "assigned"

    if payload.requirement_id:
        req = (
            await db.execute(select(ManpowerRequirement).where(ManpowerRequirement.id == payload.requirement_id))
        ).scalar_one_or_none()
        if req:
            req.fulfilled_count += 1
            req.status = "fulfilled" if req.fulfilled_count >= req.required_count else "partially_fulfilled"

    db.add(
        EmploymentHistory(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            event_type="deployed",
            description=f"Allocated as {payload.role_title}",
            effective_date=payload.start_date,
        )
    )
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
    return DeploymentResponse(
        id=dep.id,
        **data,
        status=dep.status,
        employee_name=emp.full_name,
        employee_code=emp.employee_code,
    )


@router.post("/{deployment_id}/release", response_model=dict)
async def release_deployment(
    deployment_id: UUID,
    payload: ReleaseDeploymentRequest,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    dep = (
        await db.execute(
            select(Deployment).where(
                Deployment.id == deployment_id,
                Deployment.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not dep:
        raise NotFoundError("Deployment not found")
    if dep.status != "active":
        raise BusinessRuleError("Only active deployments can be released")

    dep.status = "released"
    dep.actual_release_date = payload.release_date
    dep.end_date = payload.release_date
    dep.release_reason = payload.reason

    emp = (await db.execute(select(Employee).where(Employee.id == dep.employee_id))).scalar_one()
    other_active = (
        await db.execute(
            select(func.count())
            .select_from(Deployment)
            .where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.employee_id == emp.id,
                Deployment.id != dep.id,
                Deployment.status == "active",
            )
        )
    ).scalar_one()
    if other_active == 0:
        emp.status = "available"
        emp.current_client_id = None
        emp.current_worksite_id = None

    db.add(
        EmploymentHistory(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            event_type="released",
            description=f"Released from deployment: {payload.reason}",
            effective_date=payload.release_date,
        )
    )
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="deployment.released",
        entity_type="deployment",
        entity_id=str(dep.id),
        new_value={"release_date": payload.release_date.isoformat(), "reason": payload.reason},
    )
    return {"id": str(dep.id), "status": dep.status, "employee_status": emp.status}


@router.post("/{deployment_id}/transfer", response_model=DeploymentResponse)
async def transfer_deployment(
    deployment_id: UUID,
    payload: TransferDeploymentRequest,
    current_user: CurrentUser = Depends(require_permissions("deployment:assign")),
    db: AsyncSession = Depends(get_db),
):
    prev = (
        await db.execute(
            select(Deployment).where(
                Deployment.id == deployment_id,
                Deployment.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not prev:
        raise NotFoundError("Deployment not found")
    if prev.status != "active":
        raise BusinessRuleError("Only active deployments can be transferred")

    prev.status = "transferred"
    prev.end_date = payload.effective_date
    prev.release_reason = payload.reason or "Transferred to another project/site"

    new_dep = Deployment(
        organization_id=current_user.organization_id,
        employee_id=prev.employee_id,
        client_id=payload.new_client_id,
        worksite_id=payload.new_worksite_id,
        project_id=payload.new_project_id,
        shift_id=payload.new_shift_id,
        role_title=payload.new_role_title or prev.role_title,
        deployment_type=prev.deployment_type,
        start_date=payload.effective_date,
        transferred_from_deployment_id=prev.id,
        approved_by_user_id=current_user.id,
    )
    db.add(new_dep)

    emp = (await db.execute(select(Employee).where(Employee.id == prev.employee_id))).scalar_one()
    emp.current_client_id = payload.new_client_id
    emp.current_worksite_id = payload.new_worksite_id
    emp.status = "assigned"

    db.add(
        EmploymentHistory(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            event_type="transferred",
            description=f"Transferred to new project/worksite ({payload.reason or 'Operational transfer'})",
            effective_date=payload.effective_date,
        )
    )
    await db.flush()
    return DeploymentResponse(
        id=new_dep.id,
        employee_id=new_dep.employee_id,
        client_id=new_dep.client_id,
        worksite_id=new_dep.worksite_id,
        project_id=new_dep.project_id,
        shift_id=new_dep.shift_id,
        requirement_id=new_dep.requirement_id,
        role_title=new_dep.role_title,
        deployment_type=new_dep.deployment_type,
        start_date=new_dep.start_date,
        end_date=new_dep.end_date,
        status=new_dep.status,
        employee_name=emp.full_name,
        employee_code=emp.employee_code,
    )


@router.get("/site-capacity-status", response_model=list[dict])
async def site_capacity_status(
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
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


@router.get("/project-monitoring", response_model=list[dict])
async def project_monitoring_overview(
    current_user: CurrentUser = Depends(require_permissions("deployment:view")),
    db: AsyncSession = Depends(get_db),
):
    """Module 11: Project-wise manpower monitoring (required vs deployed vs attendance vs shortages)."""
    q = select(Project).where(Project.organization_id == current_user.organization_id, Project.deleted_at.is_(None))
    if current_user.client_id:
        q = q.where(Project.client_id == current_user.client_id)
    projects = (await db.execute(q.order_by(Project.created_at.desc()))).scalars().all()
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}

    today = date.today()
    out: list[dict] = []
    for p in projects:
        deps = (
            await db.execute(
                select(Deployment).where(
                    Deployment.organization_id == current_user.organization_id,
                    Deployment.project_id == p.id,
                    Deployment.status == "active",
                )
            )
        ).scalars().all()
        deployed = len(deps)
        att_rows = (
            await db.execute(
                select(AttendanceRecord).where(
                    AttendanceRecord.organization_id == current_user.organization_id,
                    AttendanceRecord.attendance_date == today,
                    (AttendanceRecord.project_id == p.id)
                    | ((AttendanceRecord.project_id.is_(None)) & (AttendanceRecord.worksite_id == p.worksite_id)),
                )
            )
        ).scalars().all()
        present = sum(1 for a in att_rows if a.status in ("present", "late"))
        late = sum(1 for a in att_rows if a.status == "late")
        absent = sum(1 for a in att_rows if a.status == "absent")
        out.append(
            {
                "project_id": str(p.id),
                "project_code": p.project_code,
                "project_name": p.name,
                "client_name": clients.get(p.client_id),
                "worksite_name": sites.get(p.worksite_id) if p.worksite_id else "-",
                "status": p.status,
                "required": p.required_headcount,
                "deployed": deployed,
                "present_today": present,
                "late_today": late,
                "absent_today": absent,
                "vacant": max(0, p.required_headcount - deployed),
                "shortage_today": max(0, deployed - present),
                "upcoming_releases_14d": sum(
                    1 for d in deps if d.planned_release_date and d.planned_release_date <= today + timedelta(days=14)
                ),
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
