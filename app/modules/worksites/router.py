import secrets
from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.worksites.models import Department, Geofence, Worksite
from app.shared.schemas import PaginatedResponse

router = APIRouter(prefix="/worksites", tags=["Worksites & Geofences"])


class WorksiteCreate(BaseModel):
    client_id: UUID
    site_code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=200)
    address: str = Field(min_length=3, max_length=500)
    city: str | None = None
    state: str | None = None
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    geofence_radius_meters: int = Field(default=150, ge=20, le=5000)
    required_headcount: int = Field(default=0, ge=0)
    supervisor_user_id: UUID | None = None
    emergency_contact: str | None = None
    site_instructions: str | None = None


class WorksiteUpdate(BaseModel):
    name: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    geofence_radius_meters: int | None = None
    required_headcount: int | None = None
    supervisor_user_id: UUID | None = None
    site_instructions: str | None = None
    is_active: bool | None = None


class WorksiteResponse(WorksiteCreate):
    id: UUID
    qr_secret_token: str
    is_active: bool


class DepartmentCreate(BaseModel):
    worksite_id: UUID | None = None
    name: str
    code: str


class DepartmentResponse(DepartmentCreate):
    id: UUID


class GeofenceCreate(BaseModel):
    worksite_id: UUID
    name: str
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    radius_meters: int = Field(default=150, ge=20, le=5000)


class GeofenceResponse(GeofenceCreate):
    id: UUID
    is_active: bool


@router.get("", response_model=PaginatedResponse[WorksiteResponse])
async def list_worksites(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    client_id: UUID | None = None,
    search: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("worksites:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Worksite).where(
        Worksite.organization_id == current_user.organization_id,
        Worksite.deleted_at.is_(None),
    )
    if current_user.client_id:
        q = q.where(Worksite.client_id == current_user.client_id)
    elif client_id:
        q = q.where(Worksite.client_id == client_id)

    if search:
        like = f"%{search.strip()}%"
        q = q.where((Worksite.name.ilike(like)) | (Worksite.site_code.ilike(like)) | (Worksite.city.ilike(like)))

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = (await db.execute(q.order_by(Worksite.name).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return PaginatedResponse(
        items=[
            WorksiteResponse(
                id=w.id,
                client_id=w.client_id,
                site_code=w.site_code,
                name=w.name,
                address=w.address,
                city=w.city,
                state=w.state,
                latitude=w.latitude,
                longitude=w.longitude,
                geofence_radius_meters=w.geofence_radius_meters,
                required_headcount=w.required_headcount,
                supervisor_user_id=w.supervisor_user_id,
                emergency_contact=w.emergency_contact,
                site_instructions=w.site_instructions,
                qr_secret_token=w.qr_secret_token,
                is_active=w.is_active,
            )
            for w in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )


@router.post("", response_model=WorksiteResponse, status_code=201)
async def create_worksite(
    payload: WorksiteCreate,
    current_user: CurrentUser = Depends(require_permissions("worksites:create")),
    db: AsyncSession = Depends(get_db),
):
    dup = (
        await db.execute(
            select(Worksite).where(
                Worksite.organization_id == current_user.organization_id,
                Worksite.site_code == payload.site_code,
            )
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"Worksite code '{payload.site_code}' already exists")

    ws = Worksite(
        organization_id=current_user.organization_id,
        qr_secret_token=f"SITEQR-{secrets.token_hex(8).upper()}",
        **payload.model_dump(),
    )
    db.add(ws)
    await db.flush()
    db.add(
        Geofence(
            organization_id=current_user.organization_id,
            worksite_id=ws.id,
            name="Primary Perimeter",
            latitude=ws.latitude,
            longitude=ws.longitude,
            radius_meters=ws.geofence_radius_meters,
        )
    )
    return WorksiteResponse(
        id=ws.id,
        **payload.model_dump(),
        qr_secret_token=ws.qr_secret_token,
        is_active=ws.is_active,
    )


@router.patch("/{worksite_id}", response_model=WorksiteResponse)
async def update_worksite(
    worksite_id: UUID,
    payload: WorksiteUpdate,
    current_user: CurrentUser = Depends(require_permissions("worksites:edit")),
    db: AsyncSession = Depends(get_db),
):
    ws = (
        await db.execute(
            select(Worksite).where(
                Worksite.id == worksite_id,
                Worksite.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not ws:
        raise NotFoundError("Worksite not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(ws, k, v)
    return WorksiteResponse(
        id=ws.id,
        client_id=ws.client_id,
        site_code=ws.site_code,
        name=ws.name,
        address=ws.address,
        city=ws.city,
        state=ws.state,
        latitude=ws.latitude,
        longitude=ws.longitude,
        geofence_radius_meters=ws.geofence_radius_meters,
        required_headcount=ws.required_headcount,
        supervisor_user_id=ws.supervisor_user_id,
        emergency_contact=ws.emergency_contact,
        site_instructions=ws.site_instructions,
        qr_secret_token=ws.qr_secret_token,
        is_active=ws.is_active,
    )


@router.get("/{worksite_id}/geofences", response_model=list[GeofenceResponse])
async def list_geofences(
    worksite_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("worksites:view")),
    db: AsyncSession = Depends(get_db),
):
    ws = (
        await db.execute(
            select(Worksite).where(Worksite.id == worksite_id, Worksite.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not ws:
        raise NotFoundError("Worksite not found")
    if current_user.client_id and ws.client_id != current_user.client_id:
        raise ForbiddenError("Cannot access geofences of another client")

    rows = (
        await db.execute(select(Geofence).where(Geofence.worksite_id == worksite_id))
    ).scalars().all()
    return [
        GeofenceResponse(
            id=g.id,
            worksite_id=g.worksite_id,
            name=g.name,
            latitude=g.latitude,
            longitude=g.longitude,
            radius_meters=g.radius_meters,
            is_active=g.is_active,
        )
        for g in rows
    ]


@router.post("/geofences", response_model=GeofenceResponse, status_code=201)
async def add_geofence(
    payload: GeofenceCreate,
    current_user: CurrentUser = Depends(require_permissions("worksites:edit")),
    db: AsyncSession = Depends(get_db),
):
    g = Geofence(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(g)
    await db.flush()
    return GeofenceResponse(id=g.id, **payload.model_dump(), is_active=g.is_active)


@router.get("/departments/list", response_model=list[DepartmentResponse])
async def list_departments(
    worksite_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("worksites:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Department).where(Department.organization_id == current_user.organization_id)
    if worksite_id:
        q = q.where(Department.worksite_id == worksite_id)
    rows = (await db.execute(q.order_by(Department.name))).scalars().all()
    return [DepartmentResponse(id=d.id, worksite_id=d.worksite_id, name=d.name, code=d.code) for d in rows]


@router.post("/departments", response_model=DepartmentResponse, status_code=201)
async def create_department(
    payload: DepartmentCreate,
    current_user: CurrentUser = Depends(require_permissions("worksites:edit")),
    db: AsyncSession = Depends(get_db),
):
    d = Department(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(d)
    await db.flush()
    return DepartmentResponse(id=d.id, **payload.model_dump())
