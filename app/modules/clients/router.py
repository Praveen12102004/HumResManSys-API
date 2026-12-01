from datetime import date, timedelta
from decimal import Decimal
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
from app.modules.clients.models import (
    Client,
    ClientCommunication,
    ClientContact,
    ClientContract,
    ContractRate,
)
from app.shared.audit import record_audit_log
from app.shared.schemas import PaginatedResponse

router = APIRouter(prefix="/clients", tags=["Clients & Contracts"])


class ClientCreate(BaseModel):
    code: str = Field(min_length=2, max_length=40)
    legal_name: str = Field(min_length=2, max_length=255)
    trade_name: str = Field(min_length=2, max_length=255)
    industry: str | None = None
    gstin: str | None = None
    pan: str | None = None
    cin: str | None = None
    registered_address: str | None = None
    billing_address: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    billing_cycle: str = "monthly"
    credit_period_days: int = Field(default=30, ge=0, le=180)
    status: str = "active"


class ClientUpdate(BaseModel):
    legal_name: str | None = None
    trade_name: str | None = None
    industry: str | None = None
    gstin: str | None = None
    billing_address: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    billing_cycle: str | None = None
    credit_period_days: int | None = None
    status: str | None = None


class ClientResponse(ClientCreate):
    id: UUID


class ContractCreate(BaseModel):
    client_id: UUID
    contract_number: str = Field(min_length=2, max_length=80)
    title: str = Field(min_length=2, max_length=200)
    start_date: date
    end_date: date
    service_charge_pct: Decimal = Decimal("10.00")
    gst_rate_pct: Decimal = Decimal("18.00")
    requires_client_attendance_approval: bool = True
    payment_terms: str | None = None


class ContractResponse(ContractCreate):
    id: UUID
    version: int
    status: str


class ContractRateCreate(BaseModel):
    contract_id: UUID
    worksite_id: UUID | None = None
    skill_category: str
    billing_unit: str = "monthly"
    base_rate: Decimal
    overtime_rate: Decimal = Decimal("0.00")
    holiday_rate: Decimal = Decimal("0.00")
    night_shift_allowance: Decimal = Decimal("0.00")


class ContractRateResponse(ContractRateCreate):
    id: UUID


@router.get("", response_model=PaginatedResponse[ClientResponse])
async def list_clients(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("clients:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Client).where(Client.organization_id == current_user.organization_id, Client.deleted_at.is_(None))
    if current_user.client_id:
        q = q.where(Client.id == current_user.client_id)
    if search:
        like = f"%{search.strip()}%"
        q = q.where((Client.trade_name.ilike(like)) | (Client.legal_name.ilike(like)) | (Client.code.ilike(like)))
    if status:
        q = q.where(Client.status == status)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = (await db.execute(q.order_by(Client.trade_name).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return PaginatedResponse(
        items=[
            ClientResponse(
                id=c.id,
                code=c.code,
                legal_name=c.legal_name,
                trade_name=c.trade_name,
                industry=c.industry,
                gstin=c.gstin,
                pan=c.pan,
                cin=c.cin,
                registered_address=c.registered_address,
                billing_address=c.billing_address,
                contact_name=c.contact_name,
                contact_email=c.contact_email,
                contact_phone=c.contact_phone,
                billing_cycle=c.billing_cycle,
                credit_period_days=c.credit_period_days,
                status=c.status,
            )
            for c in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )


@router.post("", response_model=ClientResponse, status_code=201)
async def create_client(
    payload: ClientCreate,
    current_user: CurrentUser = Depends(require_permissions("clients:create")),
    db: AsyncSession = Depends(get_db),
):
    exists = (
        await db.execute(
            select(Client).where(Client.organization_id == current_user.organization_id, Client.code == payload.code)
        )
    ).scalar_one_or_none()
    if exists:
        raise ConflictError(f"Client code '{payload.code}' already exists")

    client = Client(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(client)
    await db.flush()
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="client.created",
        entity_type="client",
        entity_id=str(client.id),
        new_value={"code": client.code, "trade_name": client.trade_name},
    )
    return ClientResponse(id=client.id, **payload.model_dump())


@router.get("/{client_id}", response_model=ClientResponse)
async def get_client(
    client_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("clients:view")),
    db: AsyncSession = Depends(get_db),
):
    if current_user.client_id and current_user.client_id != client_id:
        raise ForbiddenError("Cannot access another client's record")
    c = (
        await db.execute(
            select(Client).where(
                Client.id == client_id,
                Client.organization_id == current_user.organization_id,
                Client.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not c:
        raise NotFoundError("Client not found")
    return ClientResponse(
        id=c.id,
        code=c.code,
        legal_name=c.legal_name,
        trade_name=c.trade_name,
        industry=c.industry,
        gstin=c.gstin,
        pan=c.pan,
        cin=c.cin,
        registered_address=c.registered_address,
        billing_address=c.billing_address,
        contact_name=c.contact_name,
        contact_email=c.contact_email,
        contact_phone=c.contact_phone,
        billing_cycle=c.billing_cycle,
        credit_period_days=c.credit_period_days,
        status=c.status,
    )


@router.patch("/{client_id}", response_model=ClientResponse)
async def update_client(
    client_id: UUID,
    payload: ClientUpdate,
    current_user: CurrentUser = Depends(require_permissions("clients:edit")),
    db: AsyncSession = Depends(get_db),
):
    c = (
        await db.execute(
            select(Client).where(Client.id == client_id, Client.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not c:
        raise NotFoundError("Client not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(c, k, v)
    return ClientResponse(
        id=c.id,
        code=c.code,
        legal_name=c.legal_name,
        trade_name=c.trade_name,
        industry=c.industry,
        gstin=c.gstin,
        pan=c.pan,
        cin=c.cin,
        registered_address=c.registered_address,
        billing_address=c.billing_address,
        contact_name=c.contact_name,
        contact_email=c.contact_email,
        contact_phone=c.contact_phone,
        billing_cycle=c.billing_cycle,
        credit_period_days=c.credit_period_days,
        status=c.status,
    )


@router.get("/contracts/list", response_model=list[ContractResponse])
async def list_contracts(
    client_id: UUID | None = None,
    expiring_within_days: int | None = None,
    current_user: CurrentUser = Depends(require_permissions("contracts:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(ClientContract).where(
        ClientContract.organization_id == current_user.organization_id,
        ClientContract.deleted_at.is_(None),
    )
    if current_user.client_id:
        q = q.where(ClientContract.client_id == current_user.client_id)
    elif client_id:
        q = q.where(ClientContract.client_id == client_id)

    if expiring_within_days is not None:
        cutoff = date.today() + timedelta(days=expiring_within_days)
        q = q.where(ClientContract.end_date <= cutoff, ClientContract.status == "active")

    rows = (await db.execute(q.order_by(ClientContract.end_date))).scalars().all()
    return [
        ContractResponse(
            id=r.id,
            client_id=r.client_id,
            contract_number=r.contract_number,
            title=r.title,
            start_date=r.start_date,
            end_date=r.end_date,
            service_charge_pct=r.service_charge_pct,
            gst_rate_pct=r.gst_rate_pct,
            requires_client_attendance_approval=r.requires_client_attendance_approval,
            payment_terms=r.payment_terms,
            version=r.version,
            status=r.status,
        )
        for r in rows
    ]


@router.post("/contracts", response_model=ContractResponse, status_code=201)
async def create_contract(
    payload: ContractCreate,
    current_user: CurrentUser = Depends(require_permissions("contracts:create")),
    db: AsyncSession = Depends(get_db),
):
    contract = ClientContract(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(contract)
    await db.flush()
    return ContractResponse(
        id=contract.id,
        **payload.model_dump(),
        version=contract.version,
        status=contract.status,
    )


@router.get("/contracts/{contract_id}/rates", response_model=list[ContractRateResponse])
async def list_contract_rates(
    contract_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("contracts:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(ContractRate).where(
                ContractRate.organization_id == current_user.organization_id,
                ContractRate.contract_id == contract_id,
            )
        )
    ).scalars().all()
    return [
        ContractRateResponse(
            id=r.id,
            contract_id=r.contract_id,
            worksite_id=r.worksite_id,
            skill_category=r.skill_category,
            billing_unit=r.billing_unit,
            base_rate=r.base_rate,
            overtime_rate=r.overtime_rate,
            holiday_rate=r.holiday_rate,
            night_shift_allowance=r.night_shift_allowance,
        )
        for r in rows
    ]


@router.post("/contracts/rates", response_model=ContractRateResponse, status_code=201)
async def add_contract_rate(
    payload: ContractRateCreate,
    current_user: CurrentUser = Depends(require_permissions("contracts:edit")),
    db: AsyncSession = Depends(get_db),
):
    rate = ContractRate(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(rate)
    await db.flush()
    return ContractRateResponse(id=rate.id, **payload.model_dump())


class ClientContactCreate(BaseModel):
    client_id: UUID
    full_name: str
    role_type: str = "operations"
    designation: str | None = None
    email: str | None = None
    phone: str | None = None
    is_primary: bool = False


class ClientCommunicationCreate(BaseModel):
    client_id: UUID
    project_id: UUID | None = None
    requirement_id: UUID | None = None
    comm_type: str = "follow_up"
    subject: str
    summary: str
    follow_up_date: date | None = None


@router.get("/{client_id}/contacts", response_model=list[dict])
async def list_client_contacts(
    client_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("clients:view")),
    db: AsyncSession = Depends(get_db),
):
    if current_user.client_id and current_user.client_id != client_id:
        raise ForbiddenError("Cannot view contacts for another client")
    rows = (
        await db.execute(
            select(ClientContact).where(
                ClientContact.organization_id == current_user.organization_id,
                ClientContact.client_id == client_id,
            )
        )
    ).scalars().all()
    return [
        {
            "id": str(c.id),
            "client_id": str(c.client_id),
            "full_name": c.full_name,
            "role_type": c.role_type,
            "designation": c.designation,
            "email": c.email,
            "phone": c.phone,
            "is_primary": c.is_primary,
        }
        for c in rows
    ]


@router.post("/contacts", status_code=201)
async def add_client_contact(
    payload: ClientContactCreate,
    current_user: CurrentUser = Depends(require_permissions("clients:edit")),
    db: AsyncSession = Depends(get_db),
):
    contact = ClientContact(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(contact)
    await db.flush()
    return {"id": str(contact.id)}


@router.get("/{client_id}/communications", response_model=list[dict])
async def list_client_communications(
    client_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("clients:view")),
    db: AsyncSession = Depends(get_db),
):
    if current_user.client_id and current_user.client_id != client_id:
        raise ForbiddenError("Cannot view communications for another client")
    rows = (
        await db.execute(
            select(ClientCommunication)
            .where(
                ClientCommunication.organization_id == current_user.organization_id,
                ClientCommunication.client_id == client_id,
            )
            .order_by(ClientCommunication.created_at.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(cm.id),
            "client_id": str(cm.client_id),
            "project_id": str(cm.project_id) if cm.project_id else None,
            "requirement_id": str(cm.requirement_id) if cm.requirement_id else None,
            "comm_type": cm.comm_type,
            "subject": cm.subject,
            "summary": cm.summary,
            "follow_up_date": cm.follow_up_date.isoformat() if cm.follow_up_date else None,
            "status": cm.status,
            "created_at": cm.created_at.isoformat(),
        }
        for cm in rows
    ]


@router.post("/communications", status_code=201)
async def log_client_communication(
    payload: ClientCommunicationCreate,
    current_user: CurrentUser = Depends(require_permissions("clients:edit")),
    db: AsyncSession = Depends(get_db),
):
    cm = ClientCommunication(
        organization_id=current_user.organization_id,
        logged_by_user_id=current_user.id,
        **payload.model_dump(),
    )
    db.add(cm)
    await db.flush()
    return {"id": str(cm.id), "status": cm.status}


@router.patch("/communications/{comm_id}/resolve", response_model=dict)
async def resolve_client_communication(
    comm_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("clients:edit")),
    db: AsyncSession = Depends(get_db),
):
    cm = (
        await db.execute(
            select(ClientCommunication).where(
                ClientCommunication.id == comm_id,
                ClientCommunication.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not cm:
        raise NotFoundError("Communication log not found")
    cm.status = "resolved"
    return {"id": str(cm.id), "status": cm.status}
