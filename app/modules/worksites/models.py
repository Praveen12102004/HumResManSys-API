import uuid

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TenantScopedMixin, TimestampMixin


class Worksite(Base, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "worksites"
    __table_args__ = (
        UniqueConstraint("organization_id", "site_code", name="uq_worksite_org_code"),
        Index("ix_worksite_client", "organization_id", "client_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    site_code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str] = mapped_column(String(500), nullable=False)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geofence_radius_meters: Mapped[int] = mapped_column(Integer, default=150, nullable=False)
    required_headcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    qr_secret_token: Mapped[str] = mapped_column(String(120), nullable=False)
    supervisor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    emergency_contact: Mapped[str | None] = mapped_column(String(120), nullable=True)
    site_instructions: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Department(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "departments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    worksite_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("worksites.id", ondelete="CASCADE"), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)


class Geofence(Base, TenantScopedMixin, TimestampMixin):
    """Supports multiple geofence polygons/circles per worksite."""

    __tablename__ = "geofences"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    worksite_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("worksites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    radius_meters: Mapped[int] = mapped_column(Integer, default=150, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
