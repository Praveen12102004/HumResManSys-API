from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord, LeaveRequest
from app.modules.clients.models import Client
from app.modules.deployment.models import Deployment, ManpowerRequirement
from app.modules.employees.models import Employee
from app.modules.finance.models import Invoice
from app.modules.payroll.models import PayrollRecord
from app.modules.projects.models import Project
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
    elif report_type == "projects":
        projs = (
            await db.execute(
                select(Project).where(Project.organization_id == org_id, Project.deleted_at.is_(None))
            )
        ).scalars().all()
        clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == org_id))).scalars().all()}
        deps = (await db.execute(select(Deployment).where(Deployment.organization_id == org_id, Deployment.status == "active"))).scalars().all()
        headers = ["Project Code", "Project Name", "Client", "Start Date", "Required", "Deployed", "Vacancies", "Status"]
        rows = [
            [
                p.project_code,
                p.name,
                clients.get(p.client_id, "-"),
                p.start_date.isoformat(),
                p.required_headcount,
                sum(1 for d in deps if d.project_id == p.id),
                max(0, p.required_headcount - sum(1 for d in deps if d.project_id == p.id)),
                p.status,
            ]
            for p in projs
        ]
    elif report_type == "allocations":
        deps = (
            await db.execute(
                select(Deployment, Employee)
                .join(Employee, Employee.id == Deployment.employee_id)
                .where(Deployment.organization_id == org_id)
                .order_by(Deployment.start_date.desc())
            )
        ).all()
        headers = ["Employee Code", "Employee Name", "Role", "Type", "Start Date", "Release Date", "Status", "Reason"]
        rows = [
            [e.employee_code, e.full_name, d.role_title, d.deployment_type, d.start_date.isoformat(), (d.actual_release_date or d.end_date or "").__str__(), d.status, d.release_reason or ""]
            for d, e in deps
        ]
    elif report_type == "requirements":
        reqs = (await db.execute(select(ManpowerRequirement).where(ManpowerRequirement.organization_id == org_id))).scalars().all()
        headers = ["Role", "Skill", "Urgency", "Required", "Fulfilled", "Start Date", "Status"]
        rows = [
            [r.role_title, r.skill_category, r.urgency, r.required_count, r.fulfilled_count, r.start_date.isoformat(), r.status]
            for r in reqs
        ]
    elif report_type == "leave":
        lvs = (
            await db.execute(
                select(LeaveRequest, Employee)
                .join(Employee, Employee.id == LeaveRequest.employee_id)
                .where(LeaveRequest.organization_id == org_id)
                .order_by(LeaveRequest.start_date.desc())
            )
        ).all()
        headers = ["Employee Code", "Employee Name", "Category", "Start Date", "End Date", "Days", "Hours", "Status", "Reason"]
        rows = [
            [e.employee_code, e.full_name, lv.request_category, lv.start_date.isoformat(), lv.end_date.isoformat(), float(lv.total_days), float(lv.permission_hours or 0), lv.status, lv.reason]
            for lv, e in lvs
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
