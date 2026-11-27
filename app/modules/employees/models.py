import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TenantScopedMixin, TimestampMixin


class Applicant(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "applicants"
    __table_args__ = (Index("ix_applicant_org_stage", "organization_id", "stage"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    mobile: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    applied_role: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_category: Mapped[str] = mapped_column(String(120), nullable=False)
    experience_years: Mapped[Decimal] = mapped_column(Numeric(4, 1), default=Decimal("0.0"), nullable=False)
    stage: Mapped[str] = mapped_column(String(40), default="applied", nullable=False)
    # applied | screening | interview | verification | offer | converted | rejected
    interview_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    converted_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class Employee(Base, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("organization_id", "employee_code", name="uq_employee_org_code"),
        Index("ix_employee_org_status", "organization_id", "status"),
        Index("ix_employee_client_site", "organization_id", "current_client_id", "current_worksite_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(20), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    mobile: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    residential_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    emergency_contact: Mapped[str | None] = mapped_column(String(120), nullable=True)
    joining_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    employment_type: Mapped[str] = mapped_column(String(40), default="contract", nullable=False)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    designation: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_category: Mapped[str] = mapped_column(String(120), nullable=False)
    experience_years: Mapped[Decimal] = mapped_column(Numeric(4, 1), default=Decimal("0.0"), nullable=False)

    # Encrypted sensitive identifiers
    aadhaar_encrypted: Mapped[str | None] = mapped_column(String(512), nullable=True)
    aadhaar_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    pan_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    uan_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    esic_ip_number: Mapped[str | None] = mapped_column(String(25), nullable=True)
    pf_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    esi_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    kyc_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Current deployment pointers for fast operational querying
    current_client_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("clients.id"), nullable=True)
    current_worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=True)
    supervisor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    photo_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)


class EmployeeBankDetail(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "employee_bank_details"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    bank_name: Mapped[str] = mapped_column(String(160), nullable=False)
    branch_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    ifsc_code: Mapped[str] = mapped_column(String(20), nullable=False)
    account_number_encrypted: Mapped[str] = mapped_column(String(512), nullable=False)
    account_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    nominee_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    nominee_relation: Mapped[str | None] = mapped_column(String(60), nullable=True)


class EmployeeSkill(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "employee_skills"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_name: Mapped[str] = mapped_column(String(120), nullable=False)
    proficiency_level: Mapped[int] = mapped_column(Integer, default=3, nullable=False)  # 1..5
    certified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class EmployeeDocument(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "employee_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_type: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    object_key: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    verification_status: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)


class EmploymentHistory(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "employment_history"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
