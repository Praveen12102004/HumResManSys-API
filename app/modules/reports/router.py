from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord
from app.modules.employees.models import Employee
from app.modules.finance.models import Invoice
from app.modules.payroll.models import PayrollRecord
from app.shared.audit import record_audit_log
from app.shared.excel_generator import generate_csv_report, generate_excel_report

router = APIRouter(prefix="/reports", tags=["Reports & Exports"])


@router.get("/export/{report_type}")
async def export_report(
    report_type: str,
    fmt: str = Query("xlsx", pattern="^(xlsx|csv)$"),
    current_user: CurrentUser = Depends(require_permissions("reports:export")),
    db: AsyncSession = Depends(get_db),
):
    org_id = current_user.organization_id
    headers: list[str] = []
    rows: list[list] = []

    if report_type == "employees":
        emps = (
            await db.execute(
                select(Employee).where(Employee.organization_id == org_id, Employee.deleted_at.is_(None))
            )
        ).scalars().all()
        headers = ["Employee Code", "Full Name", "Designation", "Skill", "Mobile", "Status", "Joining Date"]
        rows = [
            [e.employee_code, e.full_name, e.designation, e.skill_category, e.mobile, e.status, e.joining_date.isoformat()]
            for e in emps
        ]
    elif report_type == "attendance":
        att_q = (
            select(AttendanceRecord, Employee)
            .join(Employee, Employee.id == AttendanceRecord.employee_id)
            .where(AttendanceRecord.organization_id == org_id)
            .order_by(AttendanceRecord.attendance_date.desc())
        )
        if current_user.client_id:
            att_q = att_q.where(AttendanceRecord.client_id == current_user.client_id)
        recs = (await db.execute(att_q)).all()
        headers = ["Date", "Employee Code", "Name", "Status", "Working Min", "OT Min", "Geofence Verified", "Approval"]
        rows = [
            [a.attendance_date.isoformat(), e.employee_code, e.full_name, a.status, a.working_minutes, a.overtime_minutes, a.geofence_verified, a.approval_status]
            for a, e in recs
        ]
    elif report_type == "payroll":
        recs = (
            await db.execute(
                select(PayrollRecord, Employee)
                .join(Employee, Employee.id == PayrollRecord.employee_id)
                .where(PayrollRecord.organization_id == org_id)
            )
        ).all()
        headers = ["Employee Code", "Name", "Payable Days", "Gross", "PF Emp", "ESI Emp", "Total Deductions", "Net Salary"]
        rows = [
            [e.employee_code, e.full_name, float(r.payable_days), float(r.gross_earnings), float(r.pf_employee), float(r.esi_employee), float(r.total_deductions), float(r.net_salary)]
            for r, e in recs
        ]
    else:
        inv_q = select(Invoice).where(Invoice.organization_id == org_id)
        if current_user.client_id:
            inv_q = inv_q.where(Invoice.client_id == current_user.client_id)
        invs = (await db.execute(inv_q)).scalars().all()
        headers = ["Invoice Number", "Invoice Date", "Due Date", "Subtotal", "GST", "Total", "Paid", "Status"]
        rows = [
            [i.invoice_number, i.invoice_date.isoformat(), i.due_date.isoformat(), float(i.subtotal), float(i.tax_amount), float(i.total_amount), float(i.paid_amount), i.status]
            for i in invs
        ]

    await record_audit_log(
        db,
        organization_id=org_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="report.exported",
        entity_type="report",
        entity_id=report_type,
        new_value={"format": fmt, "row_count": len(rows)},
    )

    if fmt == "csv":
        data = generate_csv_report(headers, rows)
        return Response(
            content=data,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{report_type}_report.csv"'},
        )

    data = generate_excel_report(report_type.title(), headers, rows)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{report_type}_report.xlsx"'},
    )
