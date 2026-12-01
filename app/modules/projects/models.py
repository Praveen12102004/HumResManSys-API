import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TenantScopedMixin, TimestampMixin


class Project(Base, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    """Client staffing project linking Client -> Confirmed Requirement -> Worksite -> Deployments."""

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("organization_id", "project_code", name="uq_project_org_code"),
        Index("ix_project_client_status", "organization_id", "client_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(220), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("manpower_requirements.id"), nullable=True
    )
    worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=True)
    project_manager_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    client_manager_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_summary: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    required_headcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    site_contact_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    site_contact_phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    readiness_notes: Mapped[str | None] = mapped_column(String(800), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active", nullable=False)
    # planned | active | on_hold | completed | closed
