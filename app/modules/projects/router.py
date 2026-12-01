from datetime import date, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord
from app.modules.clients.models import Client
from app.modules.deployment.models import Deployment, ManpowerRequirement
from app.modules.employees.models import Employee
from app.modules.projects.models import Project
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log

router = APIRouter(prefix="/projects", tags=["Project Management"])


class ProjectCreate(BaseModel):
    project_code: str | None = None
    name: str = Field(min_length=2, max_length=220)
    client_id: UUID
    requirement_id: UUID | None = None
    worksite_id: UUID | None = None
    project_manager_user_id: UUID | None = None
    client_manager_user_id: UUID | None = None
    scope_summary: str | None = None
    start_date: date
    expected_end_date: date | None = None
    required_headcount: int = Field(default=0, ge=0)
    site_contact_name: str | None = None
    site_contact_phone: str | None = None
    readiness_notes: str | None = None
    status: str = "active"


class ProjectUpdate(BaseModel):
    name: str | None = None
    worksite_id: UUID | None = None
    scope_summary: str | None = None
    expected_end_date: date | None = None
    actual_end_date: date | None = None
    required_headcount: int | None = Field(default=None, ge=0)
    site_contact_name: str | None = None
    site_contact_phone: str | None = None
    readiness_notes: str | None = None
    status: str | None = None


class ProjectResponse(BaseModel):
    id: UUID
    project_code: str
    name: str
    client_id: UUID
    client_name: str | None = None
    requirement_id: UUID | None = None
    worksite_id: UUID | None = None
    worksite_name: str | None = None
    scope_summary: str | None = None
    start_date: date
    expected_end_date: date | None = None
    actual_end_date: date | None = None
    required_headcount: int
    deployed_count: int = 0
    present_today: int = 0
    absent_today: int = 0
    vacancies: int = 0
    site_contact_name: str | None = None
    site_contact_phone: str | None = None
    readiness_notes: str | None = None
    status: str


async def _enrich_projects(db: AsyncSession, org_id: UUID, rows: list[Project]) -> list[ProjectResponse]:
    clients = {
        c.id: c.trade_name
        for c in (await db.execute(select(Client).where(Client.organization_id == org_id))).scalars().all()
    }
    sites = {
        w.id: w.name
        for w in (await db.execute(select(Worksite).where(Worksite.organization_id == org_id))).scalars().all()
    }
    today = date.today()

    out: list[ProjectResponse] = []
    for p in rows:
        deployed = (
            await db.execute(
                select(func.count())
                .select_from(Deployment)
                .where(
                    Deployment.organization_id == org_id,
                    Deployment.project_id == p.id,
                    Deployment.status == "active",
                )
            )
        ).scalar_one()

        att_q = select(AttendanceRecord).where(
            AttendanceRecord.organization_id == org_id,
            AttendanceRecord.attendance_date == today,
        )
        if p.worksite_id:
            att_q = att_q.where(
                (AttendanceRecord.project_id == p.id) | (AttendanceRecord.worksite_id == p.worksite_id)
            )
        else:
            att_q = att_q.where(AttendanceRecord.project_id == p.id)
        today_att = (await db.execute(att_q)).scalars().all()
        present = sum(1 for a in today_att if a.status in ("present", "late"))
        absent = sum(1 for a in today_att if a.status == "absent")

        out.append(
            ProjectResponse(
                id=p.id,
                project_code=p.project_code,
                name=p.name,
                client_id=p.client_id,
                client_name=clients.get(p.client_id),
                requirement_id=p.requirement_id,
                worksite_id=p.worksite_id,
                worksite_name=sites.get(p.worksite_id) if p.worksite_id else None,
                scope_summary=p.scope_summary,
                start_date=p.start_date,
                expected_end_date=p.expected_end_date,
                actual_end_date=p.actual_end_date,
                required_headcount=p.required_headcount,
                deployed_count=deployed,
                present_today=present,
                absent_today=absent,
                vacancies=max(0, p.required_headcount - deployed),
                site_contact_name=p.site_contact_name,
                site_contact_phone=p.site_contact_phone,
                readiness_notes=p.readiness_notes,
                status=p.status,
            )
        )
    return out


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    client_id: UUID | None = None,
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("projects:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Project).where(
        Project.organization_id == current_user.organization_id,
        Project.deleted_at.is_(None),
    )
    if current_user.client_id:
        q = q.where(Project.client_id == current_user.client_id)
    elif client_id:
        q = q.where(Project.client_id == client_id)
    if status:
        q = q.where(Project.status == status)

    rows = (await db.execute(q.order_by(Project.created_at.desc()))).scalars().all()
    return await _enrich_projects(db, current_user.organization_id, list(rows))


@router.post("", response_model=ProjectResponse, status_code=201)
async def create_project(
    payload: ProjectCreate,
    current_user: CurrentUser = Depends(require_permissions("projects:create")),
    db: AsyncSession = Depends(get_db),
):
    code = payload.project_code
    if not code:
        cnt = (
            await db.execute(
                select(func.count()).select_from(Project).where(Project.organization_id == current_user.organization_id)
            )
        ).scalar_one()
        code = f"PRJ-{cnt + 101:03d}"

    dup = (
        await db.execute(
            select(Project).where(
                Project.organization_id == current_user.organization_id,
                Project.project_code == code,
            )
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"Project code '{code}' already exists")

    proj = Project(
        organization_id=current_user.organization_id,
        project_code=code,
        name=payload.name,
        client_id=payload.client_id,
        requirement_id=payload.requirement_id,
        worksite_id=payload.worksite_id,
        project_manager_user_id=payload.project_manager_user_id or current_user.id,
        client_manager_user_id=payload.client_manager_user_id,
        scope_summary=payload.scope_summary,
        start_date=payload.start_date,
        expected_end_date=payload.expected_end_date,
        required_headcount=payload.required_headcount,
        site_contact_name=payload.site_contact_name,
        site_contact_phone=payload.site_contact_phone,
        readiness_notes=payload.readiness_notes,
        status=payload.status,
    )
    db.add(proj)

    if payload.requirement_id:
        req = (
            await db.execute(
                select(ManpowerRequirement).where(
                    ManpowerRequirement.id == payload.requirement_id,
                    ManpowerRequirement.organization_id == current_user.organization_id,
                )
            )
        ).scalar_one_or_none()
        if req and req.status in ("received", "reviewed", "open"):
            req.status = "planned"

    await db.flush()
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="project.created",
        entity_type="project",
        entity_id=str(proj.id),
        new_value={"project_code": proj.project_code, "name": proj.name},
    )
    return (await _enrich_projects(db, current_user.organization_id, [proj]))[0]


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    payload: ProjectUpdate,
    current_user: CurrentUser = Depends(require_permissions("projects:edit")),
    db: AsyncSession = Depends(get_db),
):
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.organization_id == current_user.organization_id,
                Project.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not proj:
        raise NotFoundError("Project not found")

    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(proj, k, v)
    await db.flush()
    return (await _enrich_projects(db, current_user.organization_id, [proj]))[0]


@router.get("/{project_id}/monitoring", response_model=dict)
async def project_monitoring_detail(
    project_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("projects:view")),
    db: AsyncSession = Depends(get_db),
):
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.organization_id == current_user.organization_id,
                Project.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not proj:
        raise NotFoundError("Project not found")
    if current_user.client_id and proj.client_id != current_user.client_id:
        raise ForbiddenError("Cannot view another client's project")

    deps = (
        await db.execute(
            select(Deployment, Employee)
            .join(Employee, Employee.id == Deployment.employee_id)
            .where(
                Deployment.organization_id == current_user.organization_id,
                Deployment.project_id == proj.id,
                Deployment.status == "active",
            )
        )
    ).all()

    today = date.today()
    upcoming_cutoff = today + timedelta(days=14)
    upcoming_releases = [
        {
            "deployment_id": str(d.id),
            "employee_name": e.full_name,
            "role_title": d.role_title,
            "planned_release_date": d.planned_release_date.isoformat(),
        }
        for d, e in deps
        if d.planned_release_date and d.planned_release_date <= upcoming_cutoff
    ]

    enriched = (await _enrich_projects(db, current_user.organization_id, [proj]))[0]
    return {
        "project": enriched,
        "active_allocations": [
            {
                "deployment_id": str(d.id),
                "employee_id": str(e.id),
                "employee_code": e.employee_code,
                "full_name": e.full_name,
                "role_title": d.role_title,
                "start_date": d.start_date.isoformat(),
                "planned_release_date": d.planned_release_date.isoformat() if d.planned_release_date else None,
            }
            for d, e in deps
        ],
        "upcoming_releases": upcoming_releases,
    }
