import uuid
from datetime import date, time
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, ForeignKey, Index, Integer, Numeric, String, Time, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TenantScopedMixin, TimestampMixin


class Shift(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "shifts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    shift_type: Mapped[str] = mapped_column(String(40), default="day", nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    crosses_midnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    grace_period_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    min_rest_hours: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    weekly_off_days: Mapped[list[str] | None] = mapped_column(JSON, nullable=True, default=lambda: ["Sunday"])


class Holiday(Base, TenantScopedMixin, TimestampMixin):
    """Organization, client, or project-specific holiday calendar."""

    __tablename__ = "holidays"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("clients.id"), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=True)
    worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=True)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_optional: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ManpowerRequirement(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "manpower_requirements"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    worksite_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("worksites.id", ondelete="CASCADE"), nullable=False)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id"), nullable=True)
    role_title: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_category: Mapped[str] = mapped_column(String(120), nullable=False)
    required_count: Mapped[int] = mapped_column(Integer, nullable=False)
    fulfilled_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    budget_per_head: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    request_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    urgency: Mapped[str] = mapped_column(String(20), default="medium", server_default="medium", nullable=False)
    experience_required_years: Mapped[Decimal] = mapped_column(
        Numeric(4, 1), default=Decimal("0.0"), server_default="0.0", nullable=False
    )
    qualifications: Mapped[str | None] = mapped_column(String(250), nullable=True)
    shift_pattern: Mapped[str | None] = mapped_column(String(80), nullable=True)
    weekly_off_policy: Mapped[str | None] = mapped_column(String(80), nullable=True)
    clarification_notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="received", nullable=False)
    # received | reviewed | planned | partially_fulfilled | fulfilled | open | cancelled


class Deployment(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "deployments"
    __table_args__ = (
        Index("ix_deployment_emp_status", "organization_id", "employee_id", "status"),
        Index("ix_deployment_site_status", "organization_id", "worksite_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    worksite_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("worksites.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=True, index=True)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id"), nullable=True)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("manpower_requirements.id"), nullable=True)
    role_title: Mapped[str] = mapped_column(String(120), nullable=False)
    deployment_type: Mapped[str] = mapped_column(String(40), default="permanent", nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    release_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    transferred_from_deployment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)
    # pending | active | transferred | released | ended
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class ShiftAssignment(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "shift_assignments"
    __table_args__ = (Index("ix_shift_assign_emp_date", "organization_id", "employee_id", "assignment_date"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    worksite_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("worksites.id", ondelete="CASCADE"), nullable=False)
    shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False)
    assignment_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="scheduled", nullable=False)


class ShiftSwapRequest(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "shift_swap_requests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    requester_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    target_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    swap_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
