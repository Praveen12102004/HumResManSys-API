from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, require_permissions
from app.core.permissions import CurrentUser
from app.modules.organizations.models import BusinessRule, Organization

router = APIRouter(prefix="/organizations", tags=["Organizations & Business Rules"])


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    legal_name: str | None = None
    gstin: str | None = None
    pan: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None


class OrganizationUpdate(BaseModel):
    name: str | None = None
    legal_name: str | None = None
    gstin: str | None = None
    pan: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None


class BusinessRuleCreate(BaseModel):
    rule_code: str = Field(min_length=2, max_length=100)
    name: str = Field(min_length=2, max_length=200)
    scope_type: str = "organization"
    scope_id: UUID | None = None
    effective_from: date
    effective_to: date | None = None
    config_json: dict = {}


class BusinessRuleResponse(BusinessRuleCreate):
    id: UUID
    is_active: bool


@router.get("/current", response_model=OrganizationResponse)
async def get_current_organization(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    org = (
        await db.execute(select(Organization).where(Organization.id == current_user.organization_id))
    ).scalar_one()
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        legal_name=org.legal_name,
        gstin=org.gstin,
        pan=org.pan,
        email=org.email,
        phone=org.phone,
        address=org.address,
    )


@router.patch("/current", response_model=OrganizationResponse)
async def update_current_organization(
    payload: OrganizationUpdate,
    current_user: CurrentUser = Depends(require_permissions("settings:manage")),
    db: AsyncSession = Depends(get_db),
):
    org = (
        await db.execute(select(Organization).where(Organization.id == current_user.organization_id))
    ).scalar_one()
    for field, val in payload.model_dump(exclude_unset=True).items():
        setattr(org, field, val)
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        legal_name=org.legal_name,
        gstin=org.gstin,
        pan=org.pan,
        email=org.email,
        phone=org.phone,
        address=org.address,
    )


@router.get("/business-rules", response_model=list[BusinessRuleResponse])
async def list_business_rules(
    current_user: CurrentUser = Depends(require_permissions("settings:manage")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(BusinessRule)
            .where(BusinessRule.organization_id == current_user.organization_id)
            .order_by(BusinessRule.effective_from.desc())
        )
    ).scalars().all()
    return [
        BusinessRuleResponse(
            id=r.id,
            rule_code=r.rule_code,
            name=r.name,
            scope_type=r.scope_type,
            scope_id=r.scope_id,
            effective_from=r.effective_from,
            effective_to=r.effective_to,
            config_json=r.config_json,
            is_active=r.is_active,
        )
        for r in rows
    ]


@router.post("/business-rules", response_model=BusinessRuleResponse, status_code=201)
async def create_business_rule(
    payload: BusinessRuleCreate,
    current_user: CurrentUser = Depends(require_permissions("settings:manage")),
    db: AsyncSession = Depends(get_db),
):
    rule = BusinessRule(
        organization_id=current_user.organization_id,
        **payload.model_dump(),
    )
    db.add(rule)
    await db.flush()
    return BusinessRuleResponse(
        id=rule.id,
        rule_code=rule.rule_code,
        name=rule.name,
        scope_type=rule.scope_type,
        scope_id=rule.scope_id,
        effective_from=rule.effective_from,
        effective_to=rule.effective_to,
        config_json=rule.config_json,
        is_active=rule.is_active,
    )
