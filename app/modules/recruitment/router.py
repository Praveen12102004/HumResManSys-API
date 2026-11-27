from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, NotFoundError
from app.core.permissions import CurrentUser
from app.modules.employees.models import Applicant, Employee, EmployeeSkill, EmploymentHistory

router = APIRouter(prefix="/recruitment", tags=["Recruitment Pipeline"])


class ApplicantCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    mobile: str
    email: str | None = None
    applied_role: str
    skill_category: str
    experience_years: Decimal = Decimal("0.0")
    notes: str | None = None


class ApplicantUpdate(BaseModel):
    stage: str | None = None
    interview_at: datetime | None = None
    verification_status: str | None = None
    notes: str | None = None


class ApplicantResponse(ApplicantCreate):
    id: UUID
    stage: str
    interview_at: datetime | None = None
    verification_status: str
    converted_employee_id: UUID | None = None


@router.get("/applicants", response_model=list[ApplicantResponse])
async def list_applicants(
    stage: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("recruitment:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Applicant).where(Applicant.organization_id == current_user.organization_id)
    if stage:
        q = q.where(Applicant.stage == stage)
    rows = (await db.execute(q.order_by(Applicant.created_at.desc()))).scalars().all()
    return [
        ApplicantResponse(
            id=a.id,
            full_name=a.full_name,
            mobile=a.mobile,
            email=a.email,
            applied_role=a.applied_role,
            skill_category=a.skill_category,
            experience_years=a.experience_years,
            stage=a.stage,
            interview_at=a.interview_at,
            verification_status=a.verification_status,
            notes=a.notes,
            converted_employee_id=a.converted_employee_id,
        )
        for a in rows
    ]


@router.post("/applicants", response_model=ApplicantResponse, status_code=201)
async def create_applicant(
    payload: ApplicantCreate,
    current_user: CurrentUser = Depends(require_permissions("recruitment:manage")),
    db: AsyncSession = Depends(get_db),
):
    app_row = Applicant(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(app_row)
    await db.flush()
    return ApplicantResponse(
        id=app_row.id,
        **payload.model_dump(),
        stage=app_row.stage,
        interview_at=app_row.interview_at,
        verification_status=app_row.verification_status,
        converted_employee_id=None,
    )


@router.patch("/applicants/{applicant_id}", response_model=ApplicantResponse)
async def update_applicant(
    applicant_id: UUID,
    payload: ApplicantUpdate,
    current_user: CurrentUser = Depends(require_permissions("recruitment:manage")),
    db: AsyncSession = Depends(get_db),
):
    a = (
        await db.execute(
            select(Applicant).where(
                Applicant.id == applicant_id,
                Applicant.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not a:
        raise NotFoundError("Applicant not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(a, k, v)
    return ApplicantResponse(
        id=a.id,
        full_name=a.full_name,
        mobile=a.mobile,
        email=a.email,
        applied_role=a.applied_role,
        skill_category=a.skill_category,
        experience_years=a.experience_years,
        stage=a.stage,
        interview_at=a.interview_at,
        verification_status=a.verification_status,
        notes=a.notes,
        converted_employee_id=a.converted_employee_id,
    )


@router.post("/applicants/{applicant_id}/convert", response_model=dict)
async def convert_applicant_to_employee(
    applicant_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("recruitment:manage")),
    db: AsyncSession = Depends(get_db),
):
    a = (
        await db.execute(
            select(Applicant).where(
                Applicant.id == applicant_id,
                Applicant.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not a:
        raise NotFoundError("Applicant not found")
    if a.converted_employee_id:
        raise ConflictError("Applicant has already been converted to an employee")

    cnt = (
        await db.execute(
            select(func.count()).select_from(Employee).where(Employee.organization_id == current_user.organization_id)
        )
    ).scalar_one()
    emp = Employee(
        organization_id=current_user.organization_id,
        employee_code=f"EMP-{cnt + 1001:04d}",
        full_name=a.full_name,
        mobile=a.mobile,
        email=a.email,
        joining_date=date.today(),
        designation=a.applied_role,
        skill_category=a.skill_category,
        experience_years=a.experience_years,
        kyc_verified=(a.verification_status == "verified"),
        status="available",
    )
    db.add(emp)
    await db.flush()

    db.add(
        EmployeeSkill(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            skill_name=a.skill_category,
            proficiency_level=3,
        )
    )
    db.add(
        EmploymentHistory(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            event_type="converted_from_applicant",
            description=f"Converted from applicant pipeline as {a.applied_role}",
            effective_date=date.today(),
        )
    )
    a.stage = "converted"
    a.converted_employee_id = emp.id
    return {"employee_id": str(emp.id), "employee_code": emp.employee_code}
