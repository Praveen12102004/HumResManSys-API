import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TenantScopedMixin, TimestampMixin


class StatutoryConfiguration(Base, TenantScopedMixin, TimestampMixin):
    """Effective-dated Indian statutory compliance rules (PF, ESI, PT, LWF) — never hardcoded."""

    __tablename__ = "statutory_configurations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    state_code: Mapped[str] = mapped_column(String(20), default="ALL", nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    pf_employee_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("12.00"), nullable=False)
    pf_employer_epf_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("3.67"), nullable=False)
    pf_employer_eps_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("8.33"), nullable=False)
    pf_wage_ceiling: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("15000.00"), nullable=False)

    esi_employee_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0.75"), nullable=False)
    esi_employer_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("3.25"), nullable=False)
    esi_wage_ceiling: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("21000.00"), nullable=False)

    pt_monthly_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("200.00"), nullable=False)
    pt_gross_threshold: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("15000.00"), nullable=False)
    lwf_employee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("20.00"), nullable=False)
    lwf_employer_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("40.00"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SalaryStructure(Base, TenantScopedMixin, TimestampMixin):
    """Effective-dated salary configuration per employee preserving full historical salary records."""

    __tablename__ = "salary_structures"
    __table_args__ = (Index("ix_salary_struct_emp_eff", "organization_id", "employee_id", "effective_from"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    wage_type: Mapped[str] = mapped_column(String(20), default="monthly", nullable=False)  # monthly | daily | hourly
    basic_pay: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    da_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    hra_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    conveyance_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    special_allowance: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    overtime_hourly_rate: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PayrollPeriod(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "payroll_periods"
    __table_args__ = (UniqueConstraint("organization_id", "year", "month", name="uq_payroll_period_ym"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False)
    # draft | calculated | submitted | approved | locked | paid
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PayrollRecord(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "payroll_records"
    __table_args__ = (
        UniqueConstraint("organization_id", "payroll_period_id", "employee_id", name="uq_payroll_rec_period_emp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_periods.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    total_days_in_month: Mapped[int] = mapped_column(Integer, nullable=False)
    present_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    paid_leave_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0.00"), nullable=False)
    unpaid_leave_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0.00"), nullable=False)
    payable_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    overtime_hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)

    basic_earned: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    allowances_earned: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    overtime_earnings: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    gross_earnings: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    pf_employee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    pf_employer: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    esi_employee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    esi_employer: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    professional_tax: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    lwf_employee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    loan_deduction: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    other_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    total_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_salary: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    payment_status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)  # pending | paid
    has_discrepancy: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    discrepancy_note: Mapped[str | None] = mapped_column(String(400), nullable=True)


class PayrollItem(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "payroll_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component_type: Mapped[str] = mapped_column(String(20), nullable=False)  # earning | deduction | employer_contribution
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class PFRecord(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "pf_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id", ondelete="CASCADE"), nullable=False)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    uan_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    epf_wages: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employee_share: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employer_epf_share: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employer_eps_share: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    filing_status: Mapped[str] = mapped_column(String(40), default="prepared", nullable=False)


class ESIRecord(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "esi_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id", ondelete="CASCADE"), nullable=False)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    esic_ip_number: Mapped[str | None] = mapped_column(String(25), nullable=True)
    esi_wages: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employee_share: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employer_share: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    filing_status: Mapped[str] = mapped_column(String(40), default="prepared", nullable=False)


class Payslip(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "payslips"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_records.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    object_key: Mapped[str] = mapped_column(String(500), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
