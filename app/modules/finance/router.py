from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.attendance.models import AttendanceRecord
from app.modules.clients.models import Client, ClientContract, ContractRate
from app.modules.employees.models import Employee
from app.modules.finance.models import Expense, Invoice, InvoiceItem, LoanAdvance, Payment
from app.modules.organizations.models import Organization
from app.modules.payroll.models import PayrollRecord
from app.shared.audit import record_audit_log
from app.shared.pdf_generator import generate_invoice_pdf

router = APIRouter(prefix="/finance", tags=["Finance, Billing & Profitability"])


def q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class GenerateInvoiceRequest(BaseModel):
    client_id: UUID
    contract_id: UUID
    year: int
    month: int
    invoice_type: str = "tax_invoice"


class PaymentCreate(BaseModel):
    invoice_id: UUID
    payment_date: date
    amount: Decimal
    payment_mode: str = "bank_transfer"
    reference_number: str | None = None


class ExpenseCreate(BaseModel):
    client_id: UUID | None = None
    worksite_id: UUID | None = None
    category: str
    description: str
    expense_date: date
    amount: Decimal


class LoanCreate(BaseModel):
    employee_id: UUID | None = None
    request_type: str = "advance"
    principal_amount: Decimal
    monthly_deduction: Decimal
    reason: str | None = None


@router.get("/invoices", response_model=list[dict])
async def list_invoices(
    client_id: UUID | None = None,
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("invoices:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Invoice).where(Invoice.organization_id == current_user.organization_id)
    if current_user.client_id:
        q = q.where(Invoice.client_id == current_user.client_id)
    elif client_id:
        q = q.where(Invoice.client_id == client_id)
    if status:
        q = q.where(Invoice.status == status)
    rows = (await db.execute(q.order_by(Invoice.invoice_date.desc()))).scalars().all()
    clients = {c.id: c.trade_name for c in (await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))).scalars().all()}
    return [
        {
            "id": str(i.id),
            "client_id": str(i.client_id),
            "client_name": clients.get(i.client_id),
            "invoice_number": i.invoice_number,
            "invoice_type": i.invoice_type,
            "billing_period_start": i.billing_period_start.isoformat(),
            "billing_period_end": i.billing_period_end.isoformat(),
            "invoice_date": i.invoice_date.isoformat(),
            "due_date": i.due_date.isoformat(),
            "subtotal": float(i.subtotal),
            "tax_rate_pct": float(i.tax_rate_pct),
            "tax_amount": float(i.tax_amount),
            "total_amount": float(i.total_amount),
            "paid_amount": float(i.paid_amount),
            "balance_due": float(i.total_amount - i.paid_amount),
            "status": i.status,
        }
        for i in rows
    ]


@router.post("/invoices/generate", status_code=201)
async def generate_client_invoice(
    payload: GenerateInvoiceRequest,
    current_user: CurrentUser = Depends(require_permissions("invoices:create")),
    db: AsyncSession = Depends(get_db),
):
    """Generate invoice using approved billable attendance & contract rates (separate from employee salary)."""
    client = (
        await db.execute(
            select(Client).where(Client.id == payload.client_id, Client.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not client:
        raise NotFoundError("Client not found")

    contract = (
        await db.execute(
            select(ClientContract).where(
                ClientContract.id == payload.contract_id,
                ClientContract.client_id == client.id,
                ClientContract.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not contract:
        raise NotFoundError("Contract not found")

    rates = (
        await db.execute(select(ContractRate).where(ContractRate.contract_id == contract.id))
    ).scalars().all()
    if not rates:
        raise BusinessRuleError("Contract has no configured billing rates")

    period_start = date(payload.year, payload.month, 1)
    days_in_month = monthrange(payload.year, payload.month)[1]
    period_end = date(payload.year, payload.month, days_in_month)

    att_rows = (
        await db.execute(
            select(AttendanceRecord, Employee)
            .join(Employee, Employee.id == AttendanceRecord.employee_id)
            .where(
                AttendanceRecord.organization_id == current_user.organization_id,
                AttendanceRecord.client_id == client.id,
                AttendanceRecord.attendance_date >= period_start,
                AttendanceRecord.attendance_date <= period_end,
                AttendanceRecord.status.in_(["present", "late", "half_day"]),
            )
        )
    ).all()

    rate_by_skill = {r.skill_category.lower(): r for r in rates}
    default_rate = rates[0]

    # Group billable man-days & OT hours by skill category
    grouped: dict[str, dict] = {}
    for att, emp in att_rows:
        sk = emp.skill_category
        bucket = grouped.setdefault(sk, {"days": Decimal("0.0"), "ot_hours": Decimal("0.0")})
        bucket["days"] += Decimal("0.5") if att.status == "half_day" else Decimal("1.0")
        bucket["ot_hours"] += Decimal(att.overtime_minutes) / Decimal("60")

    if not grouped:
        raise BusinessRuleError("No billable attendance records found for this client in the selected period")

    cnt = (
        await db.execute(
            select(func.count()).select_from(Invoice).where(Invoice.organization_id == current_user.organization_id)
        )
    ).scalar_one()
    inv_num = f"INV-{payload.year}{payload.month:02d}-{cnt + 101:04d}"

    subtotal = Decimal("0.00")
    line_items: list[InvoiceItem] = []

    for skill, metrics in grouped.items():
        rate_obj = rate_by_skill.get(skill.lower(), default_rate)
        daily_rate = (
            rate_obj.base_rate / Decimal(days_in_month)
            if rate_obj.billing_unit == "monthly"
            else rate_obj.base_rate
        )
        man_day_amt = q2(metrics["days"] * daily_rate)
        subtotal += man_day_amt
        line_items.append(
            InvoiceItem(
                organization_id=current_user.organization_id,
                invoice_id=UUID(int=0),  # placeholder set after flush
                description=f"{skill} Manpower Deployment ({metrics['days']} man-days)",
                quantity=q2(metrics["days"]),
                unit_rate=q2(daily_rate),
                amount=man_day_amt,
            )
        )
        if metrics["ot_hours"] > 0 and rate_obj.overtime_rate > 0:
            ot_amt = q2(metrics["ot_hours"] * rate_obj.overtime_rate)
            subtotal += ot_amt
            line_items.append(
                InvoiceItem(
                    organization_id=current_user.organization_id,
                    invoice_id=UUID(int=0),
                    description=f"{skill} Overtime Hours",
                    quantity=q2(metrics["ot_hours"]),
                    unit_rate=rate_obj.overtime_rate,
                    amount=ot_amt,
                )
            )

    if contract.service_charge_pct > 0:
        svc_amt = q2(subtotal * contract.service_charge_pct / Decimal("100"))
        subtotal += svc_amt
        line_items.append(
            InvoiceItem(
                organization_id=current_user.organization_id,
                invoice_id=UUID(int=0),
                description=f"Agency Management & Service Charge ({contract.service_charge_pct}%)",
                quantity=Decimal("1.00"),
                unit_rate=svc_amt,
                amount=svc_amt,
            )
        )

    tax_amount = q2(subtotal * contract.gst_rate_pct / Decimal("100"))
    total_amount = q2(subtotal + tax_amount)

    inv = Invoice(
        organization_id=current_user.organization_id,
        client_id=client.id,
        contract_id=contract.id,
        invoice_number=inv_num,
        invoice_type=payload.invoice_type,
        billing_period_start=period_start,
        billing_period_end=period_end,
        invoice_date=date.today(),
        due_date=date.today() + timedelta(days=client.credit_period_days),
        subtotal=subtotal,
        tax_rate_pct=contract.gst_rate_pct,
        tax_amount=tax_amount,
        total_amount=total_amount,
        status="approved",
    )
    db.add(inv)
    await db.flush()

    for li in line_items:
        li.invoice_id = inv.id
        db.add(li)
    await db.flush()

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="invoice.generated",
        entity_type="invoice",
        entity_id=str(inv.id),
        new_value={"invoice_number": inv.invoice_number, "total_amount": float(inv.total_amount)},
    )
    return {"id": str(inv.id), "invoice_number": inv.invoice_number, "total_amount": float(inv.total_amount)}


@router.get("/invoices/{invoice_id}/pdf")
async def download_invoice_pdf(
    invoice_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("invoices:view")),
    db: AsyncSession = Depends(get_db),
):
    inv = (
        await db.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not inv:
        raise NotFoundError("Invoice not found")
    if current_user.client_id and inv.client_id != current_user.client_id:
        raise ForbiddenError("Cannot access another client's invoice")

    client = (await db.execute(select(Client).where(Client.id == inv.client_id))).scalar_one()
    org = (await db.execute(select(Organization).where(Organization.id == current_user.organization_id))).scalar_one()
    items = (await db.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == inv.id))).scalars().all()

    pdf_bytes = generate_invoice_pdf(
        {
            "organization_name": org.name,
            "invoice_number": inv.invoice_number,
            "client_name": client.legal_name,
            "client_gstin": client.gstin,
            "billing_period": f"{inv.billing_period_start} to {inv.billing_period_end}",
            "invoice_date": inv.invoice_date.isoformat(),
            "due_date": inv.due_date.isoformat(),
            "status": inv.status.upper(),
            "items": [
                {"description": it.description, "quantity": float(it.quantity), "unit_rate": float(it.unit_rate), "amount": float(it.amount)}
                for it in items
            ],
            "subtotal": inv.subtotal,
            "tax_rate": inv.tax_rate_pct,
            "tax_amount": inv.tax_amount,
            "total_amount": inv.total_amount,
        }
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{inv.invoice_number}.pdf"'},
    )


@router.post("/payments", status_code=201)
async def record_payment(
    payload: PaymentCreate,
    current_user: CurrentUser = Depends(require_permissions("payments:record")),
    db: AsyncSession = Depends(get_db),
):
    inv = (
        await db.execute(
            select(Invoice).where(
                Invoice.id == payload.invoice_id,
                Invoice.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not inv:
        raise NotFoundError("Invoice not found")
    if payload.amount <= 0:
        raise BusinessRuleError("Payment amount must be positive")
    if inv.paid_amount + payload.amount > inv.total_amount + Decimal("0.01"):
        raise BusinessRuleError("Payment exceeds invoice balance due")

    pay = Payment(
        organization_id=current_user.organization_id,
        invoice_id=inv.id,
        client_id=inv.client_id,
        payment_date=payload.payment_date,
        amount=payload.amount,
        payment_mode=payload.payment_mode,
        reference_number=payload.reference_number,
    )
    db.add(pay)
    inv.paid_amount += payload.amount
    inv.status = "paid" if inv.paid_amount >= inv.total_amount else "partially_paid"
    await db.flush()
    return {"id": str(pay.id), "invoice_status": inv.status, "paid_amount": float(inv.paid_amount)}


@router.get("/expenses", response_model=list[dict])
async def list_expenses(
    current_user: CurrentUser = Depends(require_permissions("finance:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Expense)
            .where(Expense.organization_id == current_user.organization_id)
            .order_by(Expense.expense_date.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(e.id),
            "category": e.category,
            "description": e.description,
            "expense_date": e.expense_date.isoformat(),
            "amount": float(e.amount),
            "client_id": str(e.client_id) if e.client_id else None,
        }
        for e in rows
    ]


@router.post("/expenses", status_code=201)
async def create_expense(
    payload: ExpenseCreate,
    current_user: CurrentUser = Depends(require_permissions("finance:manage")),
    db: AsyncSession = Depends(get_db),
):
    exp = Expense(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(exp)
    await db.flush()
    return {"id": str(exp.id)}


@router.get("/loans", response_model=list[dict])
async def list_loans(
    current_user: CurrentUser = Depends(require_permissions("loans:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(LoanAdvance).where(LoanAdvance.organization_id == current_user.organization_id)
    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(LoanAdvance.employee_id == current_user.employee_id)
    rows = (await db.execute(q.order_by(LoanAdvance.created_at.desc()))).scalars().all()
    emps = {e.id: e.full_name for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    return [
        {
            "id": str(ln.id),
            "employee_id": str(ln.employee_id),
            "employee_name": emps.get(ln.employee_id),
            "request_type": ln.request_type,
            "principal_amount": float(ln.principal_amount),
            "monthly_deduction": float(ln.monthly_deduction),
            "outstanding_balance": float(ln.outstanding_balance),
            "reason": ln.reason,
            "status": ln.status,
        }
        for ln in rows
    ]


@router.post("/loans", status_code=201)
async def apply_loan(
    payload: LoanCreate,
    current_user: CurrentUser = Depends(require_permissions("loans:apply")),
    db: AsyncSession = Depends(get_db),
):
    emp_id = current_user.employee_id or payload.employee_id
    if not emp_id:
        raise BusinessRuleError("Employee ID required")
    ln = LoanAdvance(
        organization_id=current_user.organization_id,
        employee_id=emp_id,
        request_type=payload.request_type,
        principal_amount=payload.principal_amount,
        monthly_deduction=payload.monthly_deduction,
        outstanding_balance=payload.principal_amount,
        reason=payload.reason,
    )
    db.add(ln)
    await db.flush()
    return {"id": str(ln.id), "status": ln.status}


@router.post("/loans/{loan_id}/approve", response_model=dict)
async def approve_loan(
    loan_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("loans:approve")),
    db: AsyncSession = Depends(get_db),
):
    ln = (
        await db.execute(
            select(LoanAdvance).where(
                LoanAdvance.id == loan_id,
                LoanAdvance.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not ln:
        raise NotFoundError("Loan/advance record not found")
    ln.status = "active"
    ln.approved_by_user_id = current_user.id
    return {"id": str(ln.id), "status": ln.status}


@router.get("/profitability", response_model=dict)
async def client_profitability_analysis(
    current_user: CurrentUser = Depends(require_permissions("finance:view")),
    db: AsyncSession = Depends(get_db),
):
    """Calculate Client Revenue vs Workforce Cost (Salary + Employer PF/ESI) & Gross Margin."""
    clients = (
        await db.execute(
            select(Client).where(Client.organization_id == current_user.organization_id, Client.deleted_at.is_(None))
        )
    ).scalars().all()
    invoices = (
        await db.execute(select(Invoice).where(Invoice.organization_id == current_user.organization_id))
    ).scalars().all()
    payroll_recs = (
        await db.execute(
            select(PayrollRecord, Employee)
            .join(Employee, Employee.id == PayrollRecord.employee_id)
            .where(PayrollRecord.organization_id == current_user.organization_id)
        )
    ).all()
    expenses = (
        await db.execute(select(Expense).where(Expense.organization_id == current_user.organization_id))
    ).scalars().all()

    by_client: list[dict] = []
    for cl in clients:
        rev = sum((i.subtotal for i in invoices if i.client_id == cl.id), Decimal("0.00"))
        wf_cost = sum(
            (r.gross_earnings + r.pf_employer + r.esi_employer for r, e in payroll_recs if e.current_client_id == cl.id),
            Decimal("0.00"),
        )
        direct_exp = sum((ex.amount for ex in expenses if ex.client_id == cl.id), Decimal("0.00"))
        margin = rev - wf_cost - direct_exp
        margin_pct = float((margin / rev) * 100) if rev > 0 else 0.0
        by_client.append(
            {
                "client_id": str(cl.id),
                "client_name": cl.trade_name,
                "revenue": float(rev),
                "workforce_cost": float(wf_cost),
                "direct_expenses": float(direct_exp),
                "gross_margin": float(margin),
                "margin_pct": round(margin_pct, 2),
            }
        )

    total_rev = sum(x["revenue"] for x in by_client)
    total_wf = sum(x["workforce_cost"] for x in by_client)
    total_exp = sum(float(e.amount) for e in expenses)
    return {
        "summary": {
            "total_revenue": round(total_rev, 2),
            "total_workforce_cost": round(total_wf, 2),
            "total_expenses": round(total_exp, 2),
            "net_operating_profit": round(total_rev - total_wf - total_exp, 2),
        },
        "by_client": by_client,
    }
