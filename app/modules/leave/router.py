from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import (
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    ReplacementRequest,
)
from app.modules.deployment.models import Deployment
from app.modules.employees.models import Employee
from app.shared.audit import record_audit_log
from app.shared.ws_manager import ws_manager

router = APIRouter(prefix="/leave", tags=["Leave Management"])


class LeaveApplyRequest(BaseModel):
    employee_id: UUID | None = None
    leave_type_id: UUID
    request_category: str = "leave"  # leave | permission
    start_date: date
    end_date: date
    permission_hours: Decimal | None = None
    start_time_str: str | None = None
    end_time_str: str | None = None
    reason: str


class LeaveRequestResponse(BaseModel):
    id: UUID
    employee_id: UUID
    employee_name: str | None = None
    leave_type_id: UUID
    leave_type_name: str | None = None
    request_category: str = "leave"
    start_date: date
    end_date: date
    total_days: Decimal
    permission_hours: Decimal | None = None
    start_time_str: str | None = None
    end_time_str: str | None = None
    reason: str
    status: str
    approval_remarks: str | None = None


@router.get("/types", response_model=list[dict])
async def list_leave_types(
    current_user: CurrentUser = Depends(require_permissions("leave:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(LeaveType).where(LeaveType.organization_id == current_user.organization_id))
    ).scalars().all()
    return [
        {
            "id": str(t.id),
            "code": t.code,
            "name": t.name,
            "is_paid": t.is_paid,
            "annual_quota": float(t.annual_quota),
        }
        for t in rows
    ]


@router.get("/balances", response_model=list[dict])
async def list_leave_balances(
    employee_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("leave:view")),
    db: AsyncSession = Depends(get_db),
):
    target_emp = current_user.employee_id if current_user.is_employee_only() else employee_id
    q = select(LeaveBalance).where(LeaveBalance.organization_id == current_user.organization_id)
    if target_emp:
        q = q.where(LeaveBalance.employee_id == target_emp)
    rows = (await db.execute(q)).scalars().all()
    types = {t.id: t for t in (await db.execute(select(LeaveType).where(LeaveType.organization_id == current_user.organization_id))).scalars().all()}
    return [
        {
            "id": str(b.id),
            "employee_id": str(b.employee_id),
            "leave_type_id": str(b.leave_type_id),
            "leave_type_name": types[b.leave_type_id].name if b.leave_type_id in types else "Leave",
            "year": b.year,
            "allocated_days": float(b.allocated_days),
            "used_days": float(b.used_days),
            "remaining_days": float(b.allocated_days - b.used_days),
        }
        for b in rows
    ]


@router.get("/requests", response_model=list[LeaveRequestResponse])
async def list_leave_requests(
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("leave:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(LeaveRequest).where(LeaveRequest.organization_id == current_user.organization_id)
    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(LeaveRequest.employee_id == current_user.employee_id)
    if status:
        q = q.where(LeaveRequest.status == status)
    rows = (await db.execute(q.order_by(LeaveRequest.created_at.desc()))).scalars().all()
    emps = {e.id: e.full_name for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    types = {t.id: t.name for t in (await db.execute(select(LeaveType).where(LeaveType.organization_id == current_user.organization_id))).scalars().all()}
    return [
        LeaveRequestResponse(
            id=r.id,
            employee_id=r.employee_id,
            employee_name=emps.get(r.employee_id),
            leave_type_id=r.leave_type_id,
            leave_type_name=types.get(r.leave_type_id),
            request_category=r.request_category,
            start_date=r.start_date,
            end_date=r.end_date,
            total_days=r.total_days,
            permission_hours=r.permission_hours,
            start_time_str=r.start_time_str,
            end_time_str=r.end_time_str,
            reason=r.reason,
            status=r.status,
            approval_remarks=r.approval_remarks,
        )
        for r in rows
    ]


@router.post("/requests", response_model=LeaveRequestResponse, status_code=201)
async def apply_leave(
    payload: LeaveApplyRequest,
    current_user: CurrentUser = Depends(require_permissions("leave:apply")),
    db: AsyncSession = Depends(get_db),
):
    emp_id = current_user.employee_id or payload.employee_id
    if not emp_id:
        raise BusinessRuleError("Employee ID required")
    if payload.end_date < payload.start_date:
        raise BusinessRuleError("End date must be on or after start date")

    days = (
        Decimal("0.0")
        if payload.request_category == "permission"
        else Decimal((payload.end_date - payload.start_date).days + 1)
    )
    req = LeaveRequest(
        organization_id=current_user.organization_id,
        employee_id=emp_id,
        leave_type_id=payload.leave_type_id,
        request_category=payload.request_category,
        start_date=payload.start_date,
        end_date=payload.end_date,
        total_days=days,
        permission_hours=payload.permission_hours,
        start_time_str=payload.start_time_str,
        end_time_str=payload.end_time_str,
        reason=payload.reason,
    )
    db.add(req)
    await db.flush()
    return LeaveRequestResponse(
        id=req.id,
        employee_id=req.employee_id,
        leave_type_id=req.leave_type_id,
        request_category=req.request_category,
        start_date=req.start_date,
        end_date=req.end_date,
        total_days=req.total_days,
        permission_hours=req.permission_hours,
        start_time_str=req.start_time_str,
        end_time_str=req.end_time_str,
        reason=req.reason,
        status=req.status,
        approval_remarks=req.approval_remarks,
    )


@router.post("/requests/{request_id}/decision", response_model=LeaveRequestResponse)
async def decide_leave(
    request_id: UUID,
    decision: str = Query("approved", pattern="^(approved|rejected)$"),
    remarks: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("leave:approve")),
    db: AsyncSession = Depends(get_db),
):
    req = (
        await db.execute(
            select(LeaveRequest).where(
                LeaveRequest.id == request_id,
                LeaveRequest.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not req:
        raise NotFoundError("Leave request not found")
    if req.status != "pending":
        raise BusinessRuleError("Leave request has already been processed")

    req.status = decision
    req.approval_remarks = remarks
    req.reviewed_by_user_id = current_user.id

    if decision == "approved":
        bal = (
            await db.execute(
                select(LeaveBalance).where(
                    LeaveBalance.organization_id == current_user.organization_id,
                    LeaveBalance.employee_id == req.employee_id,
                    LeaveBalance.leave_type_id == req.leave_type_id,
                    LeaveBalance.year == req.start_date.year,
                )
            )
        ).scalar_one_or_none()
        if bal:
            bal.used_days += req.total_days

        # Detect workforce shortage on deployed site & open a replacement request automatically
        dep = (
            await db.execute(
                select(Deployment).where(
                    Deployment.organization_id == current_user.organization_id,
                    Deployment.employee_id == req.employee_id,
                    Deployment.status == "active",
                )
            )
        ).scalar_one_or_none()
        emp = (await db.execute(select(Employee).where(Employee.id == req.employee_id))).scalar_one()
        if dep:
            db.add(
                ReplacementRequest(
                    organization_id=current_user.organization_id,
                    worksite_id=dep.worksite_id,
                    client_id=dep.client_id,
                    shift_id=dep.shift_id,
                    absent_employee_id=req.employee_id,
                    required_skill=emp.skill_category,
                    needed_date=req.start_date,
                    reason=f"Approved leave ({req.start_date} to {req.end_date}) for {emp.full_name}",
                )
            )
            await ws_manager.broadcast_org(
                current_user.organization_id,
                {"event": "replacement.shortage_detected", "worksite_id": str(dep.worksite_id)},
            )

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action=f"leave.{decision}",
        entity_type="leave_request",
        entity_id=str(req.id),
        new_value={"status": req.status},
    )
    return LeaveRequestResponse(
        id=req.id,
        employee_id=req.employee_id,
        leave_type_id=req.leave_type_id,
        start_date=req.start_date,
        end_date=req.end_date,
        total_days=req.total_days,
        reason=req.reason,
        status=req.status,
    )
