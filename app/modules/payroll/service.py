from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.integrations.storage import get_storage_provider
from app.modules.attendance.models import AttendanceRecord, LeaveRequest
from app.modules.clients.models import Client
from app.modules.employees.models import Employee
from app.modules.finance.models import LoanAdvance
from app.modules.organizations.models import Organization
from app.modules.payroll.models import (
    ESIRecord,
    PayrollItem,
    PayrollPeriod,
    PayrollRecord,
    Payslip,
    PFRecord,
    SalaryStructure,
    StatutoryConfiguration,
)
from app.modules.worksites.models import Worksite
from app.shared.pdf_generator import generate_payslip_pdf

TWO_PLACES = Decimal("0.01")


def q2(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


async def get_effective_statutory_config(
    db: AsyncSession, organization_id: UUID, as_of_date: date
) -> StatutoryConfiguration:
    cfg = (
        await db.execute(
            select(StatutoryConfiguration)
            .where(
                StatutoryConfiguration.organization_id == organization_id,
                StatutoryConfiguration.is_active.is_(True),
                StatutoryConfiguration.effective_from <= as_of_date,
                (StatutoryConfiguration.effective_to.is_(None))
                | (StatutoryConfiguration.effective_to >= as_of_date),
            )
            .order_by(StatutoryConfiguration.effective_from.desc())
        )
    ).scalar_one_or_none()
    if not cfg:
        raise BusinessRuleError(f"No active statutory configuration found effective for {as_of_date}")
    return cfg


async def run_payroll_calculation(
    db: AsyncSession,
    *,
    organization_id: UUID,
    period_id: UUID,
) -> tuple[PayrollPeriod, list[PayrollRecord]]:
    period = (
        await db.execute(
            select(PayrollPeriod).where(
                PayrollPeriod.id == period_id,
                PayrollPeriod.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if not period:
        raise NotFoundError("Payroll period not found")
    if period.status in ("locked", "paid"):
        raise BusinessRuleError("Locked payroll period cannot be recalculated")

    statutory = await get_effective_statutory_config(db, organization_id, period.period_end)
    days_in_month = monthrange(period.year, period.month)[1]

    # Clear existing draft records if recalculating
    existing_recs = (
        await db.execute(
            select(PayrollRecord).where(PayrollRecord.payroll_period_id == period.id)
        )
    ).scalars().all()
    for r in existing_recs:
        await db.delete(r)
    for pf in (await db.execute(select(PFRecord).where(PFRecord.payroll_period_id == period.id))).scalars().all():
        await db.delete(pf)
    for esi in (await db.execute(select(ESIRecord).where(ESIRecord.payroll_period_id == period.id))).scalars().all():
        await db.delete(esi)
    await db.flush()

    employees = (
        await db.execute(
            select(Employee).where(
                Employee.organization_id == organization_id,
                Employee.deleted_at.is_(None),
                Employee.status != "terminated",
            )
        )
    ).scalars().all()

    created_records: list[PayrollRecord] = []
    for emp in employees:
        sal = (
            await db.execute(
                select(SalaryStructure)
                .where(
                    SalaryStructure.organization_id == organization_id,
                    SalaryStructure.employee_id == emp.id,
                    SalaryStructure.effective_from <= period.period_end,
                )
                .order_by(SalaryStructure.effective_from.desc())
            )
        ).scalars().first()
        if not sal:
            continue

        # Fetch attendance for the period
        att_rows = (
            await db.execute(
                select(AttendanceRecord).where(
                    AttendanceRecord.organization_id == organization_id,
                    AttendanceRecord.employee_id == emp.id,
                    AttendanceRecord.attendance_date >= period.period_start,
                    AttendanceRecord.attendance_date <= period.period_end,
                )
            )
        ).scalars().all()

        present_days = Decimal("0.00")
        unapproved_count = 0
        ot_minutes = 0
        for a in att_rows:
            if a.status in ("present", "late", "weekly_off", "holiday"):
                present_days += Decimal("1.00")
            elif a.status == "half_day":
                present_days += Decimal("0.50")
            if a.approval_status == "pending":
                unapproved_count += 1
            ot_minutes += a.overtime_minutes

        # Approved paid leave days in period
        leaves = (
            await db.execute(
                select(LeaveRequest).where(
                    LeaveRequest.organization_id == organization_id,
                    LeaveRequest.employee_id == emp.id,
                    LeaveRequest.status == "approved",
                    LeaveRequest.start_date <= period.period_end,
                    LeaveRequest.end_date >= period.period_start,
                )
            )
        ).scalars().all()
        paid_leave_days = sum((lv.total_days for lv in leaves), Decimal("0.00"))

        # If no attendance rows exist at all yet for active employee, fallback to 0 payable unless monthly full default? No—strictly attendance-driven!
        payable_days = min(Decimal(days_in_month), present_days + paid_leave_days)
        ot_hours = q2(Decimal(ot_minutes) / Decimal("60"))

        if sal.wage_type == "daily":
            basic_earned = q2(sal.basic_pay * payable_days)
            allowances_earned = q2((sal.da_amount + sal.hra_amount + sal.conveyance_amount + sal.special_allowance) * payable_days)
        else:
            proration = payable_days / Decimal(days_in_month)
            basic_earned = q2(sal.basic_pay * proration)
            allowances_earned = q2(
                (sal.da_amount + sal.hra_amount + sal.conveyance_amount + sal.special_allowance) * proration
            )

        overtime_earnings = q2(ot_hours * sal.overtime_hourly_rate)
        gross = q2(basic_earned + allowances_earned + overtime_earnings)

        # Effective-dated PF calculation
        pf_emp = Decimal("0.00")
        pf_er = Decimal("0.00")
        if emp.pf_eligible and gross > 0:
            epf_wages = min(basic_earned + q2(sal.da_amount * (payable_days / Decimal(days_in_month)) if sal.wage_type == "monthly" else sal.da_amount), statutory.pf_wage_ceiling)
            pf_emp = q2(epf_wages * statutory.pf_employee_rate_pct / Decimal("100"))
            pf_er_epf = q2(epf_wages * statutory.pf_employer_epf_rate_pct / Decimal("100"))
            pf_er_eps = q2(epf_wages * statutory.pf_employer_eps_rate_pct / Decimal("100"))
            pf_er = pf_er_epf + pf_er_eps
            db.add(
                PFRecord(
                    organization_id=organization_id,
                    payroll_period_id=period.id,
                    employee_id=emp.id,
                    uan_number=emp.uan_number,
                    epf_wages=epf_wages,
                    employee_share=pf_emp,
                    employer_epf_share=pf_er_epf,
                    employer_eps_share=pf_er_eps,
                )
            )

        # Effective-dated ESI calculation
        esi_emp = Decimal("0.00")
        esi_er = Decimal("0.00")
        if emp.esi_eligible and Decimal("0") < gross <= statutory.esi_wage_ceiling:
            esi_emp = q2(gross * statutory.esi_employee_rate_pct / Decimal("100"))
            esi_er = q2(gross * statutory.esi_employer_rate_pct / Decimal("100"))
            db.add(
                ESIRecord(
                    organization_id=organization_id,
                    payroll_period_id=period.id,
                    employee_id=emp.id,
                    esic_ip_number=emp.esic_ip_number,
                    esi_wages=gross,
                    employee_share=esi_emp,
                    employer_share=esi_er,
                )
            )

        pt = statutory.pt_monthly_amount if gross >= statutory.pt_gross_threshold else Decimal("0.00")
        lwf = statutory.lwf_employee_amount if gross > 0 else Decimal("0.00")

        # Active loan/advance recovery
        loans = (
            await db.execute(
                select(LoanAdvance).where(
                    LoanAdvance.organization_id == organization_id,
                    LoanAdvance.employee_id == emp.id,
                    LoanAdvance.status.in_(["approved", "active"]),
                    LoanAdvance.outstanding_balance > 0,
                )
            )
        ).scalars().all()
        loan_ded = Decimal("0.00")
        for ln in loans:
            inst = min(ln.monthly_deduction, ln.outstanding_balance)
            loan_ded += inst

        total_ded = q2(pf_emp + esi_emp + pt + lwf + loan_ded)
        net_salary = max(Decimal("0.00"), q2(gross - total_ded))

        discrepancy = unapproved_count > 0
        rec = PayrollRecord(
            organization_id=organization_id,
            payroll_period_id=period.id,
            employee_id=emp.id,
            total_days_in_month=days_in_month,
            present_days=present_days,
            paid_leave_days=paid_leave_days,
            unpaid_leave_days=max(Decimal("0.00"), Decimal(days_in_month) - payable_days),
            payable_days=payable_days,
            overtime_hours=ot_hours,
            basic_earned=basic_earned,
            allowances_earned=allowances_earned,
            overtime_earnings=overtime_earnings,
            gross_earnings=gross,
            pf_employee=pf_emp,
            pf_employer=pf_er,
            esi_employee=esi_emp,
            esi_employer=esi_er,
            professional_tax=pt,
            lwf_employee=lwf,
            loan_deduction=loan_ded,
            total_deductions=total_ded,
            net_salary=net_salary,
            has_discrepancy=discrepancy,
            discrepancy_note=f"{unapproved_count} unapproved attendance records" if discrepancy else None,
        )
        db.add(rec)
        await db.flush()

        for cname, camt, ctype in [
            ("Basic Earned", basic_earned, "earning"),
            ("Allowances", allowances_earned, "earning"),
            ("Overtime", overtime_earnings, "earning"),
            ("Employee PF", pf_emp, "deduction"),
            ("Employee ESI", esi_emp, "deduction"),
            ("Professional Tax", pt, "deduction"),
            ("LWF", lwf, "deduction"),
            ("Loan/Advance Recovery", loan_ded, "deduction"),
        ]:
            if camt > 0:
                db.add(
                    PayrollItem(
                        organization_id=organization_id,
                        payroll_record_id=rec.id,
                        component_type=ctype,
                        name=cname,
                        amount=camt,
                    )
                )
        created_records.append(rec)

    period.status = "calculated"
    await db.flush()
    return period, created_records


async def render_and_store_payslip(
    db: AsyncSession, *, organization_id: UUID, record: PayrollRecord
) -> bytes:
    emp = (await db.execute(select(Employee).where(Employee.id == record.employee_id))).scalar_one()
    org = (await db.execute(select(Organization).where(Organization.id == organization_id))).scalar_one()
    period = (await db.execute(select(PayrollPeriod).where(PayrollPeriod.id == record.payroll_period_id))).scalar_one()

    client_name = "Agency Pool"
    if emp.current_client_id:
        cl = (await db.execute(select(Client).where(Client.id == emp.current_client_id))).scalar_one_or_none()
        if cl:
            client_name = cl.trade_name
    worksite_name = "-"
    if emp.current_worksite_id:
        ws = (await db.execute(select(Worksite).where(Worksite.id == emp.current_worksite_id))).scalar_one_or_none()
        if ws:
            worksite_name = ws.name

    pdf_bytes = generate_payslip_pdf(
        {
            "organization_name": org.name,
            "period_label": f"{period.year}-{period.month:02d}",
            "employee_name": emp.full_name,
            "employee_code": emp.employee_code,
            "designation": emp.designation,
            "client_name": client_name,
            "worksite_name": worksite_name,
            "uan": emp.uan_number,
            "esic_number": emp.esic_ip_number,
            "payable_days": float(record.payable_days),
            "present_days": float(record.present_days),
            "overtime_hours": float(record.overtime_hours),
            "earnings": [
                ("Basic Pay", record.basic_earned),
                ("Allowances (DA/HRA/Conv)", record.allowances_earned),
                ("Overtime Earnings", record.overtime_earnings),
            ],
            "deductions": [
                ("Provident Fund (PF)", record.pf_employee),
                ("ESI Contribution", record.esi_employee),
                ("Professional Tax", record.professional_tax),
                ("LWF", record.lwf_employee),
                ("Loan / Advance", record.loan_deduction),
            ],
            "gross_salary": record.gross_earnings,
            "total_deductions": record.total_deductions,
            "net_salary": record.net_salary,
            "employer_pf": record.pf_employer,
            "employer_esi": record.esi_employer,
        }
    )

    existing = (await db.execute(select(Payslip).where(Payslip.payroll_record_id == record.id))).scalar_one_or_none()
    if not existing:
        storage = get_storage_provider()
        key = storage.save_bytes(f"payslips/{organization_id}", f"{emp.employee_code}_{period.year}_{period.month:02d}.pdf", pdf_bytes)
        db.add(
            Payslip(
                organization_id=organization_id,
                payroll_record_id=record.id,
                employee_id=emp.id,
                object_key=key,
                published_at=datetime.now(UTC),
            )
        )
    return pdf_bytes
