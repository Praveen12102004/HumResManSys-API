import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TenantScopedMixin, TimestampMixin


class Client(Base, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_client_org_code"),
        Index("ix_client_org_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    trade_name: Mapped[str] = mapped_column(String(255), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    pan: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cin: Mapped[str | None] = mapped_column(String(30), nullable=True)
    registered_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    billing_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    billing_cycle: Mapped[str] = mapped_column(String(30), default="monthly", nullable=False)
    credit_period_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)


class ClientContact(Base, TenantScopedMixin, TimestampMixin):
    """Role-based client contacts: HR, Site Coordinator, Operations, Decision Maker."""

    __tablename__ = "client_contacts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    role_type: Mapped[str] = mapped_column(String(50), default="operations", nullable=False)
    # hr | site_coordinator | operations | decision_maker
    designation: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ClientCommunication(Base, TenantScopedMixin, TimestampMixin):
    """Client enquiries, meetings, calls, requirement clarifications & escalation follow-ups."""

    __tablename__ = "client_communications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    comm_type: Mapped[str] = mapped_column(String(40), default="follow_up", nullable=False)
    # enquiry | meeting | call | clarification | confirmation | escalation | feedback
    subject: Mapped[str] = mapped_column(String(220), nullable=False)
    summary: Mapped[str] = mapped_column(String(1500), nullable=False)
    follow_up_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False)  # open | resolved
    logged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class ClientContract(Base, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "client_contracts"
    __table_args__ = (
        UniqueConstraint("organization_id", "contract_number", name="uq_contract_org_num"),
        Index("ix_contract_client_dates", "organization_id", "client_id", "end_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    contract_number: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    service_charge_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("10.00"), nullable=False)
    gst_rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("18.00"), nullable=False)
    requires_client_attendance_approval: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    payment_terms: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)


class ContractRate(Base, TenantScopedMixin, TimestampMixin):
    """Separate contractual client billing rates (distinct from employee salary)."""

    __tablename__ = "contract_rates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    contract_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("client_contracts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=True)
    skill_category: Mapped[str] = mapped_column(String(120), nullable=False)
    billing_unit: Mapped[str] = mapped_column(String(20), default="monthly", nullable=False)
    base_rate: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    overtime_rate: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    holiday_rate: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    night_shift_allowance: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
