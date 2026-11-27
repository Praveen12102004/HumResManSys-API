from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.employees.models import Employee
from app.modules.payroll.models import (
    ESIRecord,
    PayrollPeriod,
    PayrollRecord,
    PFRecord,
    SalaryStructure,
    StatutoryConfiguration,
)
from app.modules.payroll.service import render_and_store_payslip, run_payroll_calculation
from app.shared.audit import record_audit_log
from app.shared.excel_generator import generate_excel_report

router = APIRouter(prefix="/payroll", tags=["Payroll & Statutory Compliance"])


class SalaryStructureCreate(BaseModel):
    employee_id: UUID
    wage_type: str = "monthly"
    basic_pay: Decimal
    da_amount: Decimal = Decimal("0.00")
    hra_amount: Decimal = Decimal("0.00")
    conveyance_amount: Decimal = Decimal("0.00")
    special_allowance: Decimal = Decimal("0.00")
    overtime_hourly_rate: Decimal = Decimal("0.00")
    effective_from: date


class StatutoryConfigCreate(BaseModel):
    state_code: str = "ALL"
    effective_from: date
    pf_employee_rate_pct: Decimal = Decimal("12.00")
    pf_employer_epf_rate_pct: Decimal = Decimal("3.67")
    pf_employer_eps_rate_pct: Decimal = Decimal("8.33")
    pf_wage_ceiling: Decimal = Decimal("15000.00")
    esi_employee_rate_pct: Decimal = Decimal("0.75")
    esi_employer_rate_pct: Decimal = Decimal("3.25")
    esi_wage_ceiling: Decimal = Decimal("21000.00")
    pt_monthly_amount: Decimal = Decimal("200.00")
    pt_gross_threshold: Decimal = Decimal("15000.00")


class PayrollPeriodCreate(BaseModel):
    year: int
    month: int


@router.get("/statutory-configs", response_model=list[dict])
async def list_statutory_configs(
    current_user: CurrentUser = Depends(require_permissions("compliance:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(StatutoryConfiguration)
            .where(StatutoryConfiguration.organization_id == current_user.organization_id)
            .order_by(StatutoryConfiguration.effective_from.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(c.id),
            "state_code": c.state_code,
            "effective_from": c.effective_from.isoformat(),
            "pf_employee_rate_pct": float(c.pf_employee_rate_pct),
            "pf_wage_ceiling": float(c.pf_wage_ceiling),
            "esi_employee_rate_pct": float(c.esi_employee_rate_pct),
            "esi_employer_rate_pct": float(c.esi_employer_rate_pct),
            "esi_wage_ceiling": float(c.esi_wage_ceiling),
            "pt_monthly_amount": float(c.pt_monthly_amount),
            "is_active": c.is_active,
        }
        for c in rows
    ]


@router.post("/statutory-configs", status_code=201)
async def create_statutory_config(
    payload: StatutoryConfigCreate,
    current_user: CurrentUser = Depends(require_permissions("compliance:manage")),
    db: AsyncSession = Depends(get_db),
):
    cfg = StatutoryConfiguration(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(cfg)
    await db.flush()
    return {"id": str(cfg.id)}


@router.get("/salary-structures", response_model=list[dict])
async def list_salary_structures(
    employee_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("payroll:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(SalaryStructure).where(SalaryStructure.organization_id == current_user.organization_id)
    if employee_id:
        q = q.where(SalaryStructure.employee_id == employee_id)
    rows = (await db.execute(q.order_by(SalaryStructure.effective_from.desc()))).scalars().all()
    emps = {e.id: e for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    return [
        {
            "id": str(s.id),
            "employee_id": str(s.employee_id),
            "employee_name": emps[s.employee_id].full_name if s.employee_id in emps else None,
            "wage_type": s.wage_type,
            "basic_pay": float(s.basic_pay),
            "da_amount": float(s.da_amount),
            "hra_amount": float(s.hra_amount),
            "conveyance_amount": float(s.conveyance_amount),
            "special_allowance": float(s.special_allowance),
            "overtime_hourly_rate": float(s.overtime_hourly_rate),
            "effective_from": s.effective_from.isoformat(),
            "is_current": s.is_current,
        }
        for s in rows
    ]


@router.post("/salary-structures", status_code=201)
async def create_salary_structure(
    payload: SalaryStructureCreate,
    current_user: CurrentUser = Depends(require_permissions("payroll:process")),
    db: AsyncSession = Depends(get_db),
):
    prev = (
        await db.execute(
            select(SalaryStructure).where(
                SalaryStructure.organization_id == current_user.organization_id,
                SalaryStructure.employee_id == payload.employee_id,
                SalaryStructure.is_current.is_(True),
            )
        )
    ).scalars().all()
    for p in prev:
        p.is_current = False
        p.effective_to = payload.effective_from

    sal = SalaryStructure(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(sal)
    await db.flush()
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="salary_structure.updated",
        entity_type="employee",
        entity_id=str(payload.employee_id),
        new_value={"basic_pay": float(payload.basic_pay), "effective_from": payload.effective_from.isoformat()},
    )
    return {"id": str(sal.id)}


@router.get("/periods", response_model=list[dict])
async def list_payroll_periods(
    current_user: CurrentUser = Depends(require_permissions("payroll:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(PayrollPeriod)
            .where(PayrollPeriod.organization_id == current_user.organization_id)
            .order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(p.id),
            "year": p.year,
            "month": p.month,
            "period_start": p.period_start.isoformat(),
            "period_end": p.period_end.isoformat(),
            "status": p.status,
            "locked_at": p.locked_at.isoformat() if p.locked_at else None,
        }
        for p in rows
    ]


@router.post("/periods", status_code=201)
async def create_payroll_period(
    payload: PayrollPeriodCreate,
    current_user: CurrentUser = Depends(require_permissions("payroll:process")),
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(
            select(PayrollPeriod).where(
                PayrollPeriod.organization_id == current_user.organization_id,
                PayrollPeriod.year == payload.year,
                PayrollPeriod.month == payload.month,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return {"id": str(existing.id), "status": existing.status}

    last_day = monthrange(payload.year, payload.month)[1]
    period = PayrollPeriod(
        organization_id=current_user.organization_id,
        year=payload.year,
        month=payload.month,
        period_start=date(payload.year, payload.month, 1),
        period_end=date(payload.year, payload.month, last_day),
    )
    db.add(period)
    await db.flush()
    return {"id": str(period.id), "status": period.status}


@router.post("/periods/{period_id}/calculate", response_model=dict)
async def calculate_payroll(
    period_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("payroll:process")),
    db: AsyncSession = Depends(get_db),
):
    period, records = await run_payroll_calculation(
        db, organization_id=current_user.organization_id, period_id=period_id
    )
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="payroll.calculated",
        entity_type="payroll_period",
        entity_id=str(period.id),
        new_value={"employee_count": len(records)},
    )
    return {
        "period_id": str(period.id),
        "status": period.status,
        "processed_employees": len(records),
        "total_net_salary": float(sum(r.net_salary for r in records)),
    }


@router.post("/periods/{period_id}/approve", response_model=dict)
async def approve_payroll_period(
    period_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("payroll:approve")),
    db: AsyncSession = Depends(get_db),
):
    period = (
        await db.execute(
            select(PayrollPeriod).where(
                PayrollPeriod.id == period_id,
                PayrollPeriod.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not period:
        raise NotFoundError("Payroll period not found")
    if period.status in ("locked", "paid"):
        raise BusinessRuleError("Payroll period is already locked")
    period.status = "approved"
    period.approved_by_user_id = current_user.id
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="payroll.approved",
        entity_type="payroll_period",
        entity_id=str(period.id),
    )
    return {"id": str(period.id), "status": period.status}


@router.post("/periods/{period_id}/lock", response_model=dict)
async def lock_payroll_period(
    period_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("payroll:lock")),
    db: AsyncSession = Depends(get_db),
):
    period = (
        await db.execute(
            select(PayrollPeriod).where(
                PayrollPeriod.id == period_id,
                PayrollPeriod.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not period:
        raise NotFoundError("Payroll period not found")
    period.status = "locked"
    period.locked_at = datetime.now(UTC)
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="payroll.locked",
        entity_type="payroll_period",
        entity_id=str(period.id),
    )
    return {"id": str(period.id), "status": period.status}


@router.get("/records", response_model=list[dict])
async def list_payroll_records(
    period_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("payroll:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(PayrollRecord).where(PayrollRecord.organization_id == current_user.organization_id)
    if period_id:
        q = q.where(PayrollRecord.payroll_period_id == period_id)
    rows = (await db.execute(q.order_by(PayrollRecord.created_at.desc()))).scalars().all()
    emps = {e.id: e for e in (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id))).scalars().all()}
    return [
        {
            "id": str(r.id),
            "payroll_period_id": str(r.payroll_period_id),
            "employee_id": str(r.employee_id),
            "employee_code": emps[r.employee_id].employee_code if r.employee_id in emps else None,
            "employee_name": emps[r.employee_id].full_name if r.employee_id in emps else None,
            "payable_days": float(r.payable_days),
            "present_days": float(r.present_days),
            "overtime_hours": float(r.overtime_hours),
            "gross_earnings": float(r.gross_earnings),
            "pf_employee": float(r.pf_employee),
            "pf_employer": float(r.pf_employer),
            "esi_employee": float(r.esi_employee),
            "esi_employer": float(r.esi_employer),
            "other_deductions": float(r.professional_tax + r.lwf_employee + r.loan_deduction),
            "total_deductions": float(r.total_deductions),
            "net_salary": float(r.net_salary),
            "payment_status": r.payment_status,
            "has_discrepancy": r.has_discrepancy,
            "discrepancy_note": r.discrepancy_note,
        }
        for r in rows
    ]


@router.get("/my-payslips", response_model=list[dict])
async def list_my_payslips(
    current_user: CurrentUser = Depends(require_permissions("payslips:view_own")),
    db: AsyncSession = Depends(get_db),
):
    if not current_user.employee_id:
        return []
    rows = (
        await db.execute(
            select(PayrollRecord, PayrollPeriod)
            .join(PayrollPeriod, PayrollPeriod.id == PayrollRecord.payroll_period_id)
            .where(
                PayrollRecord.organization_id == current_user.organization_id,
                PayrollRecord.employee_id == current_user.employee_id,
            )
            .order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())
        )
    ).all()
    return [
        {
            "payroll_record_id": str(rec.id),
            "year": per.year,
            "month": per.month,
            "payable_days": float(rec.payable_days),
            "gross_earnings": float(rec.gross_earnings),
            "total_deductions": float(rec.total_deductions),
            "net_salary": float(rec.net_salary),
            "payment_status": rec.payment_status,
        }
        for rec, per in rows
    ]


@router.get("/records/{record_id}/payslip.pdf")
async def download_payslip_pdf(
    record_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("payslips:view_own")),
    db: AsyncSession = Depends(get_db),
):
    rec = (
        await db.execute(
            select(PayrollRecord).where(
                PayrollRecord.id == record_id,
                PayrollRecord.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not rec:
        raise NotFoundError("Payroll record not found")

    if not current_user.has_permission("payslips:view_all") and current_user.employee_id != rec.employee_id:
        raise ForbiddenError("You are not authorized to access another employee's payslip")

    pdf_bytes = await render_and_store_payslip(db, organization_id=current_user.organization_id, record=rec)
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="payslip.downloaded",
        entity_type="payroll_record",
        entity_id=str(rec.id),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="payslip_{rec.id}.pdf"'},
    )


@router.get("/periods/{period_id}/bank-statement.xlsx")
async def export_bank_statement(
    period_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("payroll:export")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(PayrollRecord, Employee)
            .join(Employee, Employee.id == PayrollRecord.employee_id)
            .where(
                PayrollRecord.organization_id == current_user.organization_id,
                PayrollRecord.payroll_period_id == period_id,
            )
        )
    ).all()
    xlsx = generate_excel_report(
        "Bank Transfer",
        ["Employee Code", "Employee Name", "Payable Days", "Gross", "Deductions", "Net Payable"],
        [
            [e.employee_code, e.full_name, float(r.payable_days), float(r.gross_earnings), float(r.total_deductions), float(r.net_salary)]
            for r, e in rows
        ],
    )
    return Response(
        content=xlsx,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="bank_statement_{period_id}.xlsx"'},
    )


@router.get("/compliance/pf-esi-summary", response_model=dict)
async def pf_esi_summary(
    period_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("compliance:view")),
    db: AsyncSession = Depends(get_db),
):
    pf_q = select(PFRecord).where(PFRecord.organization_id == current_user.organization_id)
    esi_q = select(ESIRecord).where(ESIRecord.organization_id == current_user.organization_id)
    if period_id:
        pf_q = pf_q.where(PFRecord.payroll_period_id == period_id)
        esi_q = esi_q.where(ESIRecord.payroll_period_id == period_id)

    pf_rows = (await db.execute(pf_q)).scalars().all()
    esi_rows = (await db.execute(esi_q)).scalars().all()
    emps = (await db.execute(select(Employee).where(Employee.organization_id == current_user.organization_id, Employee.deleted_at.is_(None)))).scalars().all()
    emp_map = {e.id: e for e in emps}

    missing_uan = [e.employee_code for e in emps if e.pf_eligible and not e.uan_number]
    missing_esic = [e.employee_code for e in emps if e.esi_eligible and not e.esic_ip_number]

    return {
        "pf_records": [
            {
                "id": str(r.id),
                "employee_name": emp_map[r.employee_id].full_name if r.employee_id in emp_map else "",
                "uan_number": r.uan_number,
                "epf_wages": float(r.epf_wages),
                "employee_share": float(r.employee_share),
                "employer_epf_share": float(r.employer_epf_share),
                "employer_eps_share": float(r.employer_eps_share),
                "filing_status": r.filing_status,
            }
            for r in pf_rows
        ],
        "esi_records": [
            {
                "id": str(r.id),
                "employee_name": emp_map[r.employee_id].full_name if r.employee_id in emp_map else "",
                "esic_ip_number": r.esic_ip_number,
                "esi_wages": float(r.esi_wages),
                "employee_share": float(r.employee_share),
                "employer_share": float(r.employer_share),
                "filing_status": r.filing_status,
            }
            for r in esi_rows
        ],
        "missing_uan_employees": missing_uan,
        "missing_esic_employees": missing_esic,
    }
