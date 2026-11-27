from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from app.core.geospatial import validate_geofence
from app.modules.attendance.models import AttendanceEvent, AttendanceRecord
from app.modules.deployment.models import Deployment, Shift
from app.modules.employees.models import Employee
from app.modules.worksites.models import Geofence, Worksite


async def verify_geofence_for_site(
    db: AsyncSession,
    worksite: Worksite,
    lat: float | None,
    lon: float | None,
) -> tuple[bool, float | None]:
    if lat is None or lon is None:
        return False, None

    geofences = (
        await db.execute(
            select(Geofence).where(Geofence.worksite_id == worksite.id, Geofence.is_active.is_(True))
        )
    ).scalars().all()
    zones = geofences if geofences else [worksite]
    best_distance: float | None = None
    for zone in zones:
        radius = getattr(zone, "radius_meters", None)
        if radius is None:
            radius = getattr(zone, "geofence_radius_meters", 150)
        inside, dist = validate_geofence(lat, lon, zone.latitude, zone.longitude, radius)
        if best_distance is None or dist < best_distance:
            best_distance = dist
        if inside:
            return True, dist
    return False, best_distance


def compute_shift_metrics(
    *,
    check_in_at: datetime,
    check_out_at: datetime,
    shift: Shift | None,
) -> tuple[int, int, int, int]:
    """Return (working_minutes, late_minutes, early_exit_minutes, overtime_minutes).
    Handles cross-midnight shifts cleanly.
    """
    if check_out_at <= check_in_at:
        raise BusinessRuleError("Check-out timestamp must be after check-in timestamp")

    total_span_min = int((check_out_at - check_in_at).total_seconds() // 60)
    break_min = shift.break_minutes if shift else 30
    working_minutes = max(0, total_span_min - (break_min if total_span_min > 240 else 0))

    late_minutes = 0
    early_exit_minutes = 0
    overtime_minutes = 0

    if shift:
        in_local_date = check_in_at.date()
        tz = check_in_at.tzinfo or UTC
        sched_start = datetime.combine(in_local_date, shift.start_time, tzinfo=tz)
        sched_end_date = in_local_date + timedelta(days=1) if shift.crosses_midnight else in_local_date
        sched_end = datetime.combine(sched_end_date, shift.end_time, tzinfo=tz)

        grace_cutoff = sched_start + timedelta(minutes=shift.grace_period_minutes)
        if check_in_at > grace_cutoff:
            late_minutes = int((check_in_at - sched_start).total_seconds() // 60)

        if check_out_at < sched_end:
            early_exit_minutes = int((sched_end - check_out_at).total_seconds() // 60)
        elif check_out_at > sched_end + timedelta(minutes=15):
            overtime_minutes = int((check_out_at - sched_end).total_seconds() // 60)
    else:
        if working_minutes > 480:
            overtime_minutes = working_minutes - 480

    return working_minutes, late_minutes, early_exit_minutes, overtime_minutes


async def process_punch_in(
    db: AsyncSession,
    *,
    organization_id: UUID,
    employee_id: UUID,
    worksite_id: UUID,
    shift_id: UUID | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    punch_method: str = "mobile_gps",
    qr_token: str | None = None,
    device_id: str | None = None,
    client_punch_uuid: str | None = None,
    punched_at: datetime | None = None,
) -> AttendanceRecord:
    # Idempotency check for offline sync & duplicate punch prevention
    if client_punch_uuid:
        existing_evt = (
            await db.execute(
                select(AttendanceEvent).where(AttendanceEvent.idempotency_key == client_punch_uuid)
            )
        ).scalar_one_or_none()
        if existing_evt:
            rec = (
                await db.execute(
                    select(AttendanceRecord).where(AttendanceRecord.id == existing_evt.attendance_record_id)
                )
            ).scalar_one()
            return rec

    emp = (
        await db.execute(
            select(Employee).where(Employee.id == employee_id, Employee.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")

    worksite = (
        await db.execute(
            select(Worksite).where(Worksite.id == worksite_id, Worksite.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if not worksite:
        raise NotFoundError("Worksite not found")

    # Enforce deployment authorization (cannot punch into an unauthorized worksite)
    active_dep = (
        await db.execute(
            select(Deployment).where(
                Deployment.organization_id == organization_id,
                Deployment.employee_id == employee_id,
                Deployment.worksite_id == worksite_id,
                Deployment.status == "active",
            )
        )
    ).scalar_one_or_none()
    if not active_dep and emp.current_worksite_id != worksite_id:
        raise ForbiddenError("Employee is not deployed or authorized to punch at this worksite")

    if punch_method == "qr" and qr_token != worksite.qr_secret_token:
        raise ForbiddenError("Invalid worksite QR attendance token")

    now = punched_at or datetime.now(UTC)
    att_date = now.date()
    effective_shift_id = shift_id or (active_dep.shift_id if active_dep else None)

    # Duplicate punch prevention for same shift/date
    dup_rec = (
        await db.execute(
            select(AttendanceRecord).where(
                AttendanceRecord.organization_id == organization_id,
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.attendance_date == att_date,
                AttendanceRecord.shift_id == effective_shift_id,
            )
        )
    ).scalar_one_or_none()
    if dup_rec and dup_rec.check_in_at is not None:
        raise ConflictError("Check-in already recorded for this shift today")

    geofence_ok, dist_meters = await verify_geofence_for_site(db, worksite, latitude, longitude)
    status = "present" if geofence_ok else "pending_verification"
    remarks = None if geofence_ok else (
        f"Location {dist_meters}m outside {worksite.geofence_radius_meters}m geofence"
        if dist_meters is not None
        else "GPS coordinates unavailable; requires supervisor verification"
    )

    rec = dup_rec or AttendanceRecord(
        organization_id=organization_id,
        employee_id=employee_id,
        client_id=worksite.client_id,
        worksite_id=worksite.id,
        shift_id=effective_shift_id,
        attendance_date=att_date,
    )
    rec.check_in_at = now
    rec.check_in_lat = latitude
    rec.check_in_lon = longitude
    rec.distance_from_site_meters = dist_meters
    rec.geofence_verified = geofence_ok
    rec.punch_method = punch_method
    rec.device_id = device_id
    rec.client_punch_uuid = client_punch_uuid
    rec.status = status
    rec.remarks = remarks
    if not dup_rec:
        db.add(rec)
    await db.flush()

    db.add(
        AttendanceEvent(
            organization_id=organization_id,
            attendance_record_id=rec.id,
            employee_id=employee_id,
            event_type="check_in",
            occurred_at=now,
            latitude=latitude,
            longitude=longitude,
            idempotency_key=client_punch_uuid,
        )
    )
    await db.flush()
    return rec


async def process_punch_out(
    db: AsyncSession,
    *,
    organization_id: UUID,
    employee_id: UUID,
    attendance_id: UUID | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    client_punch_uuid: str | None = None,
    punched_at: datetime | None = None,
) -> AttendanceRecord:
    if client_punch_uuid:
        existing_evt = (
            await db.execute(
                select(AttendanceEvent).where(AttendanceEvent.idempotency_key == client_punch_uuid)
            )
        ).scalar_one_or_none()
        if existing_evt:
            return (
                await db.execute(
                    select(AttendanceRecord).where(AttendanceRecord.id == existing_evt.attendance_record_id)
                )
            ).scalar_one()

    q = select(AttendanceRecord).where(
        AttendanceRecord.organization_id == organization_id,
        AttendanceRecord.employee_id == employee_id,
        AttendanceRecord.check_in_at.is_not(None),
        AttendanceRecord.check_out_at.is_(None),
    )
    if attendance_id:
        q = q.where(AttendanceRecord.id == attendance_id)
    rec = (await db.execute(q.order_by(AttendanceRecord.check_in_at.desc()))).scalar_one_or_none()
    if not rec:
        raise NotFoundError("No open check-in record found to check out")
    if rec.is_locked:
        raise BusinessRuleError("Attendance record is locked and cannot be modified")

    now = punched_at or datetime.now(UTC)
    shift = None
    if rec.shift_id:
        shift = (await db.execute(select(Shift).where(Shift.id == rec.shift_id))).scalar_one_or_none()

    check_in = rec.check_in_at
    if check_in and check_in.tzinfo is None:
        check_in = check_in.replace(tzinfo=UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)

    working_min, late_min, early_min, ot_min = compute_shift_metrics(
        check_in_at=check_in, check_out_at=now, shift=shift
    )
    rec.check_out_at = now
    rec.check_out_lat = latitude
    rec.check_out_lon = longitude
    rec.working_minutes = working_min
    rec.late_minutes = late_min
    rec.early_exit_minutes = early_min
    rec.overtime_minutes = ot_min
    if rec.geofence_verified:
        rec.status = "late" if late_min > 0 else ("half_day" if working_min < 240 else "present")

    db.add(
        AttendanceEvent(
            organization_id=organization_id,
            attendance_record_id=rec.id,
            employee_id=employee_id,
            event_type="check_out",
            occurred_at=now,
            latitude=latitude,
            longitude=longitude,
            idempotency_key=client_punch_uuid,
        )
    )
    await db.flush()
    return rec
