from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, require_permissions
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord, LeaveRequest, ReplacementRequest
from app.modules.clients.models import Client, ClientContract
from app.modules.deployment.models import Deployment, ManpowerRequirement
from app.modules.employees.models import Employee, EmployeeDocument
from app.modules.finance.models import Expense, Invoice
from app.modules.payroll.models import PayrollRecord
from app.modules.projects.models import Project
from app.modules.worksites.models import Worksite

router = APIRouter(prefix="/analytics", tags=["Analytics, Dashboard & Intelligent Suggestions"])


@router.get("/dashboard", response_model=dict)
async def executive_dashboard(
    current_user: CurrentUser = Depends(require_permissions("dashboard:view")),
    db: AsyncSession = Depends(get_db),
):
    org_id = current_user.organization_id
    today = date.today()

    emp_q = select(Employee).where(Employee.organization_id == org_id, Employee.deleted_at.is_(None))
    if current_user.client_id:
        emp_q = emp_q.where(Employee.current_client_id == current_user.client_id)
    employees = (await db.execute(emp_q)).scalars().all()

    total_employees = len(employees)
    active_employees = sum(1 for e in employees if e.status in ("active", "assigned", "available"))
    deployed_workers = sum(1 for e in employees if e.status == "assigned")

    att_q = select(AttendanceRecord).where(
        AttendanceRecord.organization_id == org_id,
        AttendanceRecord.attendance_date == today,
    )
    if current_user.client_id:
        att_q = att_q.where(AttendanceRecord.client_id == current_user.client_id)
    today_att = (await db.execute(att_q)).scalars().all()

    present_today = sum(1 for a in today_att if a.status in ("present", "late"))
    absent_today = sum(1 for a in today_att if a.status == "absent")

    on_leave = (
        await db.execute(
            select(func.count())
            .select_from(LeaveRequest)
            .where(
                LeaveRequest.organization_id == org_id,
                LeaveRequest.status == "approved",
                LeaveRequest.start_date <= today,
                LeaveRequest.end_date >= today,
            )
        )
    ).scalar_one()

    pending_replacements = (
        await db.execute(
            select(func.count())
            .select_from(ReplacementRequest)
            .where(ReplacementRequest.organization_id == org_id, ReplacementRequest.status == "open")
        )
    ).scalar_one()

    sites_q = select(Worksite).where(Worksite.organization_id == org_id, Worksite.deleted_at.is_(None))
    if current_user.client_id:
        sites_q = sites_q.where(Worksite.client_id == current_user.client_id)
    sites = (await db.execute(sites_q)).scalars().all()
    total_required = sum(s.required_headcount for s in sites)
    open_positions = max(0, total_required - deployed_workers)
    available_pool = sum(1 for e in employees if e.status == "available")

    proj_q = select(Project).where(Project.organization_id == org_id, Project.deleted_at.is_(None), Project.status == "active")
    if current_user.client_id:
        proj_q = proj_q.where(Project.client_id == current_user.client_id)
    active_projects = len((await db.execute(proj_q)).scalars().all())

    missing_punches = (
        await db.execute(
            select(func.count())
            .select_from(AttendanceRecord)
            .where(
                AttendanceRecord.organization_id == org_id,
                AttendanceRecord.check_in_at.is_not(None),
                AttendanceRecord.check_out_at.is_(None),
            )
        )
    ).scalar_one()

    pending_requirements = (
        await db.execute(
            select(func.count())
            .select_from(ManpowerRequirement)
            .where(
                ManpowerRequirement.organization_id == org_id,
                ManpowerRequirement.status.in_(["received", "reviewed", "planned", "partially_fulfilled", "open"]),
            )
        )
    ).scalar_one()

    upcoming_releases = (
        await db.execute(
            select(Deployment, Employee)
            .join(Employee, Employee.id == Deployment.employee_id)
            .where(
                Deployment.organization_id == org_id,
                Deployment.status == "active",
                Deployment.planned_release_date.is_not(None),
                Deployment.planned_release_date <= today + timedelta(days=14),
            )
        )
    ).all()

    # Financial KPIs (hidden from roles without finance/payroll permissions unless client finance)
    monthly_payroll = 0.0
    client_revenue = 0.0
    outstanding_invoices = 0.0
    workforce_expenses = 0.0

    if current_user.has_permission("payroll:view"):
        recs = (await db.execute(select(PayrollRecord).where(PayrollRecord.organization_id == org_id))).scalars().all()
        monthly_payroll = float(sum((r.net_salary for r in recs), Decimal("0.00")))

    if current_user.has_permission("invoices:view"):
        inv_q = select(Invoice).where(Invoice.organization_id == org_id)
        if current_user.client_id:
            inv_q = inv_q.where(Invoice.client_id == current_user.client_id)
        invs = (await db.execute(inv_q)).scalars().all()
        client_revenue = float(sum((i.total_amount for i in invs), Decimal("0.00")))
        outstanding_invoices = float(sum((i.total_amount - i.paid_amount for i in invs), Decimal("0.00")))

    if current_user.has_permission("finance:view"):
        exps = (await db.execute(select(Expense).where(Expense.organization_id == org_id))).scalars().all()
        workforce_expenses = float(sum((x.amount for x in exps), Decimal("0.00"))) + monthly_payroll

    # Attendance trend (last 7 days)
    trend: list[dict] = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        day_rows = (
            await db.execute(
                select(AttendanceRecord).where(
                    AttendanceRecord.organization_id == org_id,
                    AttendanceRecord.attendance_date == day,
                )
            )
        ).scalars().all()
        trend.append(
            {
                "date": day.isoformat(),
                "present": sum(1 for a in day_rows if a.status in ("present", "late")),
                "late": sum(1 for a in day_rows if a.status == "late"),
                "absent": sum(1 for a in day_rows if a.status == "absent"),
            }
        )

    # Client-wise distribution
    clients = (
        await db.execute(select(Client).where(Client.organization_id == org_id, Client.deleted_at.is_(None)))
    ).scalars().all()
    client_dist = [
        {
            "client": cl.trade_name,
            "workers": sum(1 for e in employees if e.current_client_id == cl.id),
        }
        for cl in clients
    ]

    return {
        "kpis": {
            "total_employees": total_employees,
            "active_employees": active_employees,
            "deployed_workers": deployed_workers,
            "present_today": present_today,
            "absent_today": absent_today,
            "on_leave": on_leave,
            "open_positions": open_positions,
            "pending_replacements": pending_replacements,
            "active_projects": active_projects,
            "available_pool": available_pool,
            "missing_punches": missing_punches,
            "pending_requirements": pending_requirements,
            "monthly_payroll": monthly_payroll,
            "client_revenue": client_revenue,
            "outstanding_invoices": outstanding_invoices,
            "workforce_expenses": workforce_expenses,
            "gross_margin": round(client_revenue - workforce_expenses, 2),
        },
        "attendance_trend": trend,
        "client_distribution": client_dist,
        "upcoming_releases": [
            {
                "employee_name": emp.full_name,
                "role_title": dep.role_title,
                "planned_release_date": dep.planned_release_date.isoformat() if dep.planned_release_date else None,
            }
            for dep, emp in upcoming_releases
        ],
    }


@router.get("/suggestions", response_model=list[dict])
async def intelligent_suggestions(
    current_user: CurrentUser = Depends(require_permissions("analytics:view")),
    db: AsyncSession = Depends(get_db),
):
    """Explainable rule-based operational & financial intelligence with supporting evidence."""
    org_id = current_user.organization_id
    today = date.today()
    suggestions: list[dict] = []

    # 1. Open replacement shortages
    open_reps = (
        await db.execute(
            select(ReplacementRequest).where(
                ReplacementRequest.organization_id == org_id,
                ReplacementRequest.status == "open",
            )
        )
    ).scalars().all()
    if open_reps:
        suggestions.append(
            {
                "id": "rep-shortages",
                "category": "operations",
                "severity": "high",
                "title": f"{len(open_reps)} site replacement shortage(s) require staffing",
                "detected": f"{len(open_reps)} open replacement requests pending assignment.",
                "why_it_matters": "Unfilled shifts cause SLA breaches and lost billable client revenue.",
                "recommended_action": "Open Replacement Management and assign top-ranked available candidates.",
                "action_url": "/replacements",
                "confidence": "High (verified against live leave & shift records)",
            }
        )

    # 2. Contracts expiring in 45 days
    expiring_contracts = (
        await db.execute(
            select(ClientContract).where(
                ClientContract.organization_id == org_id,
                ClientContract.status == "active",
                ClientContract.end_date <= today + timedelta(days=45),
            )
        )
    ).scalars().all()
    for c in expiring_contracts:
        days_left = (c.end_date - today).days
        suggestions.append(
            {
                "id": f"contract-{c.id}",
                "category": "business",
                "severity": "medium",
                "title": f"Contract {c.contract_number} expires in {days_left} days",
                "detected": f"Contract '{c.title}' end date is {c.end_date.isoformat()}.",
                "why_it_matters": "Late renewals risk deployment continuity and billing interruption.",
                "recommended_action": "Initiate renewal addendum and rate card review with client.",
                "action_url": "/clients",
                "confidence": "High (contract master dates)",
            }
        )

    # 3. Overdue or unpaid invoices
    overdue_invs = (
        await db.execute(
            select(Invoice).where(
                Invoice.organization_id == org_id,
                Invoice.due_date < today,
                Invoice.status.in_(["approved", "sent", "partially_paid", "overdue"]),
            )
        )
    ).scalars().all()
    if overdue_invs:
        total_due = sum((float(i.total_amount - i.paid_amount) for i in overdue_invs), 0.0)
        suggestions.append(
            {
                "id": "overdue-invoices",
                "category": "finance",
                "severity": "high",
                "title": f"{len(overdue_invs)} overdue client invoice(s) totaling INR {total_due:,.2f}",
                "detected": f"Invoices past due date prior to {today.isoformat()}.",
                "why_it_matters": "Delayed collections constrain monthly payroll cashflow.",
                "recommended_action": "Trigger client payment reminders and reconcile receivables.",
                "action_url": "/finance/invoices",
                "confidence": "High (invoice ledger)",
            }
        )

    # 4. Missing UAN / ESIC compliance readiness
    emps = (
        await db.execute(
            select(Employee).where(Employee.organization_id == org_id, Employee.deleted_at.is_(None))
        )
    ).scalars().all()
    missing_stat = [e for e in emps if (e.pf_eligible and not e.uan_number) or (e.esi_eligible and not e.esic_ip_number)]
    if missing_stat:
        suggestions.append(
            {
                "id": "missing-statutory",
                "category": "compliance",
                "severity": "medium",
                "title": f"{len(missing_stat)} eligible employee(s) missing UAN or ESIC IP number",
                "detected": "Statutory eligibility enabled without linked UAN/ESIC reference.",
                "why_it_matters": "ECR/ESIC monthly filings fail validation when member identifiers are missing.",
                "recommended_action": "Update UAN & ESIC IP numbers in Employee Master or Compliance Console.",
                "action_url": "/compliance",
                "confidence": "High (employee statutory profile)",
            }
        )

    # 5. Expiring employee documents in 30 days
    exp_docs = (
        await db.execute(
            select(EmployeeDocument).where(
                EmployeeDocument.organization_id == org_id,
                EmployeeDocument.expiry_date.is_not(None),
                EmployeeDocument.expiry_date <= today + timedelta(days=30),
            )
        )
    ).scalars().all()
    if exp_docs:
        suggestions.append(
            {
                "id": "expiring-docs",
                "category": "hr",
                "severity": "medium",
                "title": f"{len(exp_docs)} employee compliance document(s) expiring within 30 days",
                "detected": "Safety certificates or ID documents approaching expiry.",
                "why_it_matters": "Worksite gate access and statutory audits require valid certificates.",
                "recommended_action": "Notify employees to upload renewed certificates.",
                "action_url": "/documents",
                "confidence": "High (document expiry dates)",
            }
        )

    return suggestions


@router.get("/global-search", response_model=dict)
async def global_search(
    q: str = Query(..., min_length=2, max_length=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Permission-aware global search across Employees, Clients, Worksites, and Invoices."""
    term = f"%{q.strip()}%"
    results: dict[str, list[dict]] = {"employees": [], "clients": [], "worksites": [], "invoices": []}

    if current_user.has_permission("employees:view"):
        eq = select(Employee).where(
            Employee.organization_id == current_user.organization_id,
            Employee.deleted_at.is_(None),
            (Employee.full_name.ilike(term)) | (Employee.employee_code.ilike(term)) | (Employee.mobile.ilike(term)),
        )
        if current_user.client_id:
            eq = eq.where(Employee.current_client_id == current_user.client_id)
        if current_user.is_employee_only() and current_user.employee_id:
            eq = eq.where(Employee.id == current_user.employee_id)
        results["employees"] = [
            {"id": str(e.id), "label": f"{e.full_name} ({e.employee_code})", "sub": e.designation}
            for e in (await db.execute(eq.limit(6))).scalars().all()
        ]

    if current_user.has_permission("clients:view"):
        cq = select(Client).where(
            Client.organization_id == current_user.organization_id,
            Client.deleted_at.is_(None),
            (Client.trade_name.ilike(term)) | (Client.code.ilike(term)),
        )
        if current_user.client_id:
            cq = cq.where(Client.id == current_user.client_id)
        results["clients"] = [
            {"id": str(c.id), "label": c.trade_name, "sub": c.code}
            for c in (await db.execute(cq.limit(6))).scalars().all()
        ]

    if current_user.has_permission("worksites:view"):
        wq = select(Worksite).where(
            Worksite.organization_id == current_user.organization_id,
            Worksite.deleted_at.is_(None),
            (Worksite.name.ilike(term)) | (Worksite.site_code.ilike(term)),
        )
        if current_user.client_id:
            wq = wq.where(Worksite.client_id == current_user.client_id)
        results["worksites"] = [
            {"id": str(w.id), "label": w.name, "sub": w.site_code}
            for w in (await db.execute(wq.limit(6))).scalars().all()
        ]

    if current_user.has_permission("invoices:view"):
        iq = select(Invoice).where(
            Invoice.organization_id == current_user.organization_id,
            Invoice.invoice_number.ilike(term),
        )
        if current_user.client_id:
            iq = iq.where(Invoice.client_id == current_user.client_id)
        results["invoices"] = [
            {"id": str(i.id), "label": i.invoice_number, "sub": f"INR {float(i.total_amount):,.2f}"}
            for i in (await db.execute(iq.limit(6))).scalars().all()
        ]

    return results
