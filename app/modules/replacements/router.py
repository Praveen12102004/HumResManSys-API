from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import ReplacementAssignment, ReplacementRequest
from app.modules.clients.models import Client
from app.modules.deployment.models import Deployment, ShiftAssignment
from app.modules.employees.models import Employee, EmployeeSkill
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log
from app.shared.ws_manager import ws_manager

router = APIRouter(prefix="/replacements", tags=["Smart Replacement Engine"])


class ReplacementCreate(BaseModel):
    worksite_id: UUID
    client_id: UUID
    shift_id: UUID | None = None
    absent_employee_id: UUID | None = None
    required_skill: str
    needed_date: date
    reason: str


class ReplacementApproveRequest(BaseModel):
    replacement_employee_id: UUID
    additional_cost: Decimal = Decimal("0.00")


@router.get("/requests", response_model=list[dict])
async def list_replacement_requests(
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("replacements:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(ReplacementRequest).where(ReplacementRequest.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(ReplacementRequest.client_id == current_user.client_id)
    if status:
        q = q.where(ReplacementRequest.status == status)
    rows = (await db.execute(q.order_by(ReplacementRequest.needed_date))).scalars().all()
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    emps = {e.id: e.full_name for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}

    return [
        {
            "id": str(r.id),
            "worksite_id": str(r.worksite_id),
            "worksite_name": sites.get(r.worksite_id),
            "client_id": str(r.client_id),
            "client_name": clients.get(r.client_id),
            "shift_id": str(r.shift_id) if r.shift_id else None,
            "absent_employee_name": emps.get(r.absent_employee_id) if r.absent_employee_id else None,
            "required_skill": r.required_skill,
            "needed_date": r.needed_date.isoformat(),
            "reason": r.reason,
            "status": r.status,
        }
        for r in rows
    ]


@router.post("/requests", status_code=201)
async def create_replacement_request(
    payload: ReplacementCreate,
    current_user: CurrentUser = Depends(require_permissions("replacements:recommend")),
    db: AsyncSession = Depends(get_db),
):
    req = ReplacementRequest(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(req)
    await db.flush()
    return {"id": str(req.id), "status": req.status}


@router.get("/requests/{request_id}/recommendations", response_model=list[dict])
async def recommend_replacements(
    request_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("replacements:recommend")),
    db: AsyncSession = Depends(get_db),
):
    """Rank available & conflict-free replacement candidates by skill, experience, and site suitability."""
    req = (
        await db.execute(
            select(ReplacementRequest).where(
                ReplacementRequest.id == request_id,
                ReplacementRequest.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not req:
        raise NotFoundError("Replacement request not found")

    candidates = (
        await db.execute(
            select(Employee).where(
                Employee.organization_id == current_user.organization_id,
                Employee.deleted_at.is_(None),
                Employee.status.in_(["available", "active"]),
            )
        )
    ).scalars().all()

    busy_emp_ids = set(
        (
            await db.execute(
                select(ShiftAssignment.employee_id).where(
                    ShiftAssignment.organization_id == current_user.organization_id,
                    ShiftAssignment.assignment_date == req.needed_date,
                )
            )
        ).scalars().all()
    )
    active_deployed_ids = set(
        (
            await db.execute(
                select(Deployment.employee_id).where(
                    Deployment.organization_id == current_user.organization_id,
                    Deployment.status == "active",
                    Deployment.worksite_id != req.worksite_id,
                )
            )
        ).scalars().all()
    )

    skills_rows = (
        await db.execute(
            select(EmployeeSkill).where(EmployeeSkill.organization_id == current_user.organization_id)
        )
    ).scalars().all()
    emp_skills: dict[UUID, list[str]] = {}
    for sk in skills_rows:
        emp_skills.setdefault(sk.employee_id, []).append(sk.skill_name.lower())

    ranked: list[dict] = []
    req_skill_lower = req.required_skill.lower()
    for emp in candidates:
        if emp.id == req.absent_employee_id:
            continue
        if emp.id in busy_emp_ids:
            continue  # Never recommend overlapping shift assignment

        score = 30
        reasons: list[str] = []
        if req_skill_lower in emp.skill_category.lower() or req_skill_lower in emp_skills.get(emp.id, []):
            score += 45
            reasons.append("Exact skill match")
        if emp.status == "available" and emp.id not in active_deployed_ids:
            score += 15
            reasons.append("Immediately available")
        elif emp.id in active_deployed_ids:
            score -= 20
            reasons.append("Deployed elsewhere (transfer needed)")
        if emp.kyc_verified:
            score += 10
            reasons.append("KYC verified")

        ranked.append(
            {
                "employee_id": str(emp.id),
                "employee_code": emp.employee_code,
                "full_name": emp.full_name,
                "designation": emp.designation,
                "skill_category": emp.skill_category,
                "experience_years": float(emp.experience_years),
                "status": emp.status,
                "match_score": max(0, min(100, score)),
                "reasons": reasons,
                "shift_conflict": False,
            }
        )

    ranked.sort(key=lambda x: x["match_score"], reverse=True)
    return ranked[:15]


@router.post("/requests/{request_id}/approve", response_model=dict)
async def approve_replacement_assignment(
    request_id: UUID,
    payload: ReplacementApproveRequest,
    current_user: CurrentUser = Depends(require_permissions("replacements:approve")),
    db: AsyncSession = Depends(get_db),
):
    req = (
        await db.execute(
            select(ReplacementRequest).where(
                ReplacementRequest.id == request_id,
                ReplacementRequest.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not req:
        raise NotFoundError("Replacement request not found")
    if req.status != "open":
        raise BusinessRuleError("Replacement request is no longer open")

    # Enforce no overlapping shift assignment on needed_date
    conflict = (
        await db.execute(
            select(ShiftAssignment).where(
                ShiftAssignment.organization_id == current_user.organization_id,
                ShiftAssignment.employee_id == payload.replacement_employee_id,
                ShiftAssignment.assignment_date == req.needed_date,
            )
        )
    ).scalar_one_or_none()
    if conflict:
        raise BusinessRuleError("Replacement employee already has a conflicting shift on this date")

    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == payload.replacement_employee_id,
                Employee.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Replacement employee not found")

    assignment = ReplacementAssignment(
        organization_id=current_user.organization_id,
        replacement_request_id=req.id,
        replacement_employee_id=emp.id,
        match_score=90,
        additional_cost=payload.additional_cost,
        approved_by_user_id=current_user.id,
    )
    db.add(assignment)

    db.add(
        Deployment(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            client_id=req.client_id,
            worksite_id=req.worksite_id,
            shift_id=req.shift_id,
            role_title=emp.designation,
            deployment_type="replacement",
            start_date=req.needed_date,
            end_date=req.needed_date,
            status="active",
            approved_by_user_id=current_user.id,
        )
    )
    if req.shift_id:
        db.add(
            ShiftAssignment(
                organization_id=current_user.organization_id,
                employee_id=emp.id,
                worksite_id=req.worksite_id,
                shift_id=req.shift_id,
                assignment_date=req.needed_date,
                status="scheduled",
            )
        )

    req.status = "assigned"
    emp.current_client_id = req.client_id
    emp.current_worksite_id = req.worksite_id
    emp.status = "assigned"

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="replacement.approved",
        entity_type="replacement_request",
        entity_id=str(req.id),
        new_value={"replacement_employee_id": str(emp.id)},
    )
    await ws_manager.broadcast_org(
        current_user.organization_id,
        {"event": "replacement.assigned", "request_id": str(req.id), "employee_name": emp.full_name},
    )
    return {"status": "assigned", "assignment_id": str(assignment.id)}
