from datetime import date, datetime
from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceCorrection, AttendanceRecord
from app.modules.attendance.service import process_punch_in, process_punch_out
from app.modules.clients.models import Client
from app.modules.employees.models import Employee
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log
from app.shared.schemas import MessageResponse, PaginatedResponse
from app.shared.ws_manager import ws_manager

router = APIRouter(prefix="/attendance", tags=["Attendance & Geofencing"])


class PunchInRequest(BaseModel):
    employee_id: UUID | None = None
    worksite_id: UUID
    shift_id: UUID | None = None
    latitude: float | None = None
    longitude: float | None = None
    punch_method: str = "mobile_gps"
    qr_token: str | None = None
    device_id: str | None = None
    client_punch_uuid: str | None = None
    punched_at: datetime | None = None


class PunchOutRequest(BaseModel):
    employee_id: UUID | None = None
    attendance_id: UUID | None = None
    latitude: float | None = None
    longitude: float | None = None
    client_punch_uuid: str | None = None
    punched_at: datetime | None = None


class OfflinePunchBatchItem(BaseModel):
    action: str  # check_in | check_out
    worksite_id: UUID | None = None
    shift_id: UUID | None = None
    latitude: float | None = None
    longitude: float | None = None
    device_id: str | None = None
    client_punch_uuid: str
    punched_at: datetime


class AttendanceResponse(BaseModel):
    id: UUID
    employee_id: UUID
    employee_name: str | None = None
    employee_code: str | None = None
    client_id: UUID
    client_name: str | None = None
    worksite_id: UUID
    worksite_name: str | None = None
    shift_id: UUID | None = None
    attendance_date: date
    check_in_at: datetime | None = None
    check_out_at: datetime | None = None
    distance_from_site_meters: float | None = None
    geofence_verified: bool
    punch_method: str
    working_minutes: int
    overtime_minutes: int
    late_minutes: int
    status: str
    approval_status: str
    is_locked: bool
    remarks: str | None = None


class CorrectionRequestCreate(BaseModel):
    attendance_record_id: UUID
    requested_check_in: datetime | None = None
    requested_check_out: datetime | None = None
    reason: str


@router.get("", response_model=PaginatedResponse[AttendanceResponse])
async def list_attendance(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    date_from: date | None = None,
    date_to: date | None = None,
    client_id: UUID | None = None,
    worksite_id: UUID | None = None,
    status: str | None = None,
    approval_status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("attendance:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(AttendanceRecord).where(AttendanceRecord.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(AttendanceRecord.client_id == current_user.client_id)
    elif client_id:
        q = q.where(AttendanceRecord.client_id == client_id)

    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(AttendanceRecord.employee_id == current_user.employee_id)

    if worksite_id:
        q = q.where(AttendanceRecord.worksite_id == worksite_id)
    if status:
        q = q.where(AttendanceRecord.status == status)
    if approval_status:
        q = q.where(AttendanceRecord.approval_status == approval_status)
    if date_from:
        q = q.where(AttendanceRecord.attendance_date >= date_from)
    if date_to:
        q = q.where(AttendanceRecord.attendance_date <= date_to)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = (
        await db.execute(
            q.order_by(AttendanceRecord.attendance_date.desc(), AttendanceRecord.check_in_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    emps = {e.id: e for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    sites = {w.id: w.name for w in (await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))).scalars().all()}

    return PaginatedResponse(
        items=[
            AttendanceResponse(
                id=r.id,
                employee_id=r.employee_id,
                employee_name=emps[r.employee_id].full_name if r.employee_id in emps else None,
                employee_code=emps[r.employee_id].employee_code if r.employee_id in emps else None,
                client_id=r.client_id,
                client_name=clients.get(r.client_id),
                worksite_id=r.worksite_id,
                worksite_name=sites.get(r.worksite_id),
                shift_id=r.shift_id,
                attendance_date=r.attendance_date,
                check_in_at=r.check_in_at,
                check_out_at=r.check_out_at,
                distance_from_site_meters=r.distance_from_site_meters,
                geofence_verified=r.geofence_verified,
                punch_method=r.punch_method,
                working_minutes=r.working_minutes,
                overtime_minutes=r.overtime_minutes,
                late_minutes=r.late_minutes,
                status=r.status,
                approval_status=r.approval_status,
                is_locked=r.is_locked,
                remarks=r.remarks,
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )


@router.post("/punch-in", response_model=AttendanceResponse, status_code=201)
async def punch_in(
    payload: PunchInRequest,
    current_user: CurrentUser = Depends(require_permissions("attendance:punch")),
    db: AsyncSession = Depends(get_db),
):
    emp_id = current_user.employee_id or payload.employee_id
    if not emp_id:
        raise BusinessRuleError("Employee profile required to punch in")
    if current_user.is_employee_only() and payload.employee_id and payload.employee_id != current_user.employee_id:
        raise ForbiddenError("Cannot punch in for another employee")

    rec = await process_punch_in(
        db,
        organization_id=current_user.organization_id,
        employee_id=emp_id,
        worksite_id=payload.worksite_id,
        shift_id=payload.shift_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        punch_method=payload.punch_method,
        qr_token=payload.qr_token,
        device_id=payload.device_id,
        client_punch_uuid=payload.client_punch_uuid,
        punched_at=payload.punched_at,
    )
    await ws_manager.broadcast_org(
        current_user.organization_id,
        {"event": "attendance.punch_in", "employee_id": str(emp_id), "worksite_id": str(payload.worksite_id)},
    )
    return AttendanceResponse(
        id=rec.id,
        employee_id=rec.employee_id,
        client_id=rec.client_id,
        worksite_id=rec.worksite_id,
        shift_id=rec.shift_id,
        attendance_date=rec.attendance_date,
        check_in_at=rec.check_in_at,
        check_out_at=rec.check_out_at,
        distance_from_site_meters=rec.distance_from_site_meters,
        geofence_verified=rec.geofence_verified,
        punch_method=rec.punch_method,
        working_minutes=rec.working_minutes,
        overtime_minutes=rec.overtime_minutes,
        late_minutes=rec.late_minutes,
        status=rec.status,
        approval_status=rec.approval_status,
        is_locked=rec.is_locked,
        remarks=rec.remarks,
    )


@router.post("/punch-out", response_model=AttendanceResponse)
async def punch_out(
    payload: PunchOutRequest,
    current_user: CurrentUser = Depends(require_permissions("attendance:punch")),
    db: AsyncSession = Depends(get_db),
):
    emp_id = current_user.employee_id or payload.employee_id
    if not emp_id:
        raise BusinessRuleError("Employee profile required to punch out")

    rec = await process_punch_out(
        db,
        organization_id=current_user.organization_id,
        employee_id=emp_id,
        attendance_id=payload.attendance_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        client_punch_uuid=payload.client_punch_uuid,
        punched_at=payload.punched_at,
    )
    await ws_manager.broadcast_org(
        current_user.organization_id,
        {"event": "attendance.punch_out", "employee_id": str(emp_id), "working_minutes": rec.working_minutes},
    )
    return AttendanceResponse(
        id=rec.id,
        employee_id=rec.employee_id,
        client_id=rec.client_id,
        worksite_id=rec.worksite_id,
        shift_id=rec.shift_id,
        attendance_date=rec.attendance_date,
        check_in_at=rec.check_in_at,
        check_out_at=rec.check_out_at,
        distance_from_site_meters=rec.distance_from_site_meters,
        geofence_verified=rec.geofence_verified,
        punch_method=rec.punch_method,
        working_minutes=rec.working_minutes,
        overtime_minutes=rec.overtime_minutes,
        late_minutes=rec.late_minutes,
        status=rec.status,
        approval_status=rec.approval_status,
        is_locked=rec.is_locked,
        remarks=rec.remarks,
    )


@router.post("/sync-offline", response_model=dict)
async def sync_offline_punches(
    items: list[OfflinePunchBatchItem],
    current_user: CurrentUser = Depends(require_permissions("attendance:punch")),
    db: AsyncSession = Depends(get_db),
):
    emp_id = current_user.employee_id
    if not emp_id:
        raise BusinessRuleError("Employee profile required for offline sync")
    synced = 0
    for item in sorted(items, key=lambda x: x.punched_at):
        if item.action == "check_in" and item.worksite_id:
            await process_punch_in(
                db,
                organization_id=current_user.organization_id,
                employee_id=emp_id,
                worksite_id=item.worksite_id,
                shift_id=item.shift_id,
                latitude=item.latitude,
                longitude=item.longitude,
                punch_method="offline_sync",
                device_id=item.device_id,
                client_punch_uuid=item.client_punch_uuid,
                punched_at=item.punched_at,
            )
            synced += 1
        elif item.action == "check_out":
            await process_punch_out(
                db,
                organization_id=current_user.organization_id,
                employee_id=emp_id,
                latitude=item.latitude,
                longitude=item.longitude,
                client_punch_uuid=item.client_punch_uuid,
                punched_at=item.punched_at,
            )
            synced += 1
    return {"synced_count": synced}


@router.post("/{attendance_id}/approve", response_model=AttendanceResponse)
async def approve_attendance(
    attendance_id: UUID,
    decision: str = Query("approve", pattern="^(approve|reject)$"),
    current_user: CurrentUser = Depends(require_permissions("attendance:approve")),
    db: AsyncSession = Depends(get_db),
):
    rec = (
        await db.execute(
            select(AttendanceRecord).where(
                AttendanceRecord.id == attendance_id,
                AttendanceRecord.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not rec:
        raise NotFoundError("Attendance record not found")
    if current_user.client_id and rec.client_id != current_user.client_id:
        raise ForbiddenError("Cannot approve attendance for another client")
    if rec.is_locked:
        raise BusinessRuleError("Attendance record is locked")

    if decision == "reject":
        rec.approval_status = "rejected"
    else:
        rec.approval_status = "client_approved" if current_user.is_client_user() else "supervisor_approved"
        if rec.status == "pending_verification":
            rec.status = "present"
    rec.approved_by_user_id = current_user.id

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action=f"attendance.{decision}",
        entity_type="attendance_record",
        entity_id=str(rec.id),
        new_value={"approval_status": rec.approval_status},
    )
    return AttendanceResponse(
        id=rec.id,
        employee_id=rec.employee_id,
        client_id=rec.client_id,
        worksite_id=rec.worksite_id,
        shift_id=rec.shift_id,
        attendance_date=rec.attendance_date,
        check_in_at=rec.check_in_at,
        check_out_at=rec.check_out_at,
        distance_from_site_meters=rec.distance_from_site_meters,
        geofence_verified=rec.geofence_verified,
        punch_method=rec.punch_method,
        working_minutes=rec.working_minutes,
        overtime_minutes=rec.overtime_minutes,
        late_minutes=rec.late_minutes,
        status=rec.status,
        approval_status=rec.approval_status,
        is_locked=rec.is_locked,
        remarks=rec.remarks,
    )


@router.post("/lock-month", response_model=MessageResponse)
async def lock_monthly_attendance(
    year: int,
    month: int,
    current_user: CurrentUser = Depends(require_permissions("attendance:lock")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AttendanceRecord).where(
                AttendanceRecord.organization_id == current_user.organization_id,
            )
        )
    ).scalars().all()
    locked_count = 0
    for r in rows:
        if r.attendance_date.year == year and r.attendance_date.month == month and not r.is_locked:
            r.is_locked = True
            locked_count += 1
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="attendance.month_locked",
        entity_type="attendance_period",
        entity_id=f"{year}-{month:02d}",
        new_value={"locked_records": locked_count},
    )
    return MessageResponse(message=f"Locked {locked_count} attendance records for {year}-{month:02d}")


@router.post("/corrections", status_code=201)
async def request_attendance_correction(
    payload: CorrectionRequestCreate,
    current_user: CurrentUser = Depends(require_permissions("attendance:view")),
    db: AsyncSession = Depends(get_db),
):
    rec = (
        await db.execute(
            select(AttendanceRecord).where(
                AttendanceRecord.id == payload.attendance_record_id,
                AttendanceRecord.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not rec:
        raise NotFoundError("Attendance record not found")
    if rec.is_locked:
        raise BusinessRuleError("Cannot request correction on locked attendance without reopening")
    corr = AttendanceCorrection(
        organization_id=current_user.organization_id,
        attendance_record_id=rec.id,
        employee_id=rec.employee_id,
        requested_check_in=payload.requested_check_in,
        requested_check_out=payload.requested_check_out,
        reason=payload.reason,
    )
    db.add(corr)
    await db.flush()
    return {"id": str(corr.id), "status": corr.status}
