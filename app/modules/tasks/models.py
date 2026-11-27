import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TenantScopedMixin, TimestampMixin


class Task(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    worksite_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=False, index=True)
    assigned_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    instructions: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    priority: Mapped[str] = mapped_column(String(30), default="medium", nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="assigned", nullable=False)
    # assigned | accepted | in_progress | completed | overdue | rejected | verified
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentReport(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "incident_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    worksite_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("worksites.id"), nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(60), nullable=False)  # safety | incident | misconduct | grievance | observation
    severity: Mapped[str] = mapped_column(String(30), default="medium", nullable=False)
    description: Mapped[str] = mapped_column(String(1500), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False)
