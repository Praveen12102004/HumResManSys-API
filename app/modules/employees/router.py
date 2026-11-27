import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.core.security import decrypt_sensitive, encrypt_sensitive, mask_bank_account
from app.modules.clients.models import Client
from app.modules.employees.models import (
    Employee,
    EmployeeBankDetail,
    EmployeeSkill,
    EmploymentHistory,
)
from app.modules.organizations.models import Organization
from app.modules.worksites.models import Worksite
from app.shared.audit import record_audit_log
from app.shared.pdf_generator import generate_employee_id_card_pdf
from app.shared.schemas import MessageResponse, PaginatedResponse

router = APIRouter(prefix="/employees", tags=["Employees & Workforce Master"])


class EmployeeCreate(BaseModel):
    employee_code: str | None = None
    full_name: str = Field(min_length=2, max_length=200)
    gender: str | None = None
    date_of_birth: date | None = None
    mobile: str = Field(min_length=8, max_length=20)
    email: str | None = None
    residential_address: str | None = None
    emergency_contact: str | None = None
    joining_date: date
    employment_type: str = "contract"
    department: str | None = None
    designation: str
    skill_category: str
    experience_years: Decimal = Decimal("0.0")
    aadhaar_number: str | None = None
    pan_number: str | None = None
    uan_number: str | None = None
    esic_ip_number: str | None = None
    pf_eligible: bool = True
    esi_eligible: bool = True
    current_client_id: UUID | None = None
    current_worksite_id: UUID | None = None
    status: str = "active"
    bank_name: str | None = None
    ifsc_code: str | None = None
    bank_account_number: str | None = None


class EmployeeUpdate(BaseModel):
    full_name: str | None = None
    mobile: str | None = None
    email: str | None = None
    residential_address: str | None = None
    designation: str | None = None
    skill_category: str | None = None
    department: str | None = None
    uan_number: str | None = None
    esic_ip_number: str | None = None
    pf_eligible: bool | None = None
    esi_eligible: bool | None = None
    kyc_verified: bool | None = None
    status: str | None = None
    exit_date: date | None = None


class EmployeeResponse(BaseModel):
    id: UUID
    employee_code: str
    full_name: str
    gender: str | None = None
    mobile: str
    email: str | None = None
    joining_date: date
    employment_type: str
    department: str | None = None
    designation: str
    skill_category: str
    experience_years: Decimal
    aadhaar_masked: str | None = None
    pan_number: str | None = None
    uan_number: str | None = None
    esic_ip_number: str | None = None
    pf_eligible: bool
    esi_eligible: bool
    kyc_verified: bool
    current_client_id: UUID | None = None
    current_worksite_id: UUID | None = None
    client_name: str | None = None
    worksite_name: str | None = None
    bank_account_masked: str | None = None
    status: str


def _to_response(
    emp: Employee,
    *,
    client_name: str | None = None,
    worksite_name: str | None = None,
    bank_last4: str | None = None,
) -> EmployeeResponse:
    return EmployeeResponse(
        id=emp.id,
        employee_code=emp.employee_code,
        full_name=emp.full_name,
        gender=emp.gender,
        mobile=emp.mobile,
        email=emp.email,
        joining_date=emp.joining_date,
        employment_type=emp.employment_type,
        department=emp.department,
        designation=emp.designation,
        skill_category=emp.skill_category,
        experience_years=emp.experience_years,
        aadhaar_masked=f"XXXX-XXXX-{emp.aadhaar_last4}" if emp.aadhaar_last4 else None,
        pan_number=emp.pan_number,
        uan_number=emp.uan_number,
        esic_ip_number=emp.esic_ip_number,
        pf_eligible=emp.pf_eligible,
        esi_eligible=emp.esi_eligible,
        kyc_verified=emp.kyc_verified,
        current_client_id=emp.current_client_id,
        current_worksite_id=emp.current_worksite_id,
        client_name=client_name,
        worksite_name=worksite_name,
        bank_account_masked=mask_bank_account(f"XXXXXX{bank_last4}") if bank_last4 else None,
        status=emp.status,
    )


@router.get("", response_model=PaginatedResponse[EmployeeResponse])
async def list_employees(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    status: str | None = None,
    client_id: UUID | None = None,
    worksite_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("employees:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Employee).where(
        Employee.organization_id == current_user.organization_id,
        Employee.deleted_at.is_(None),
    )
    if current_user.client_id:
        q = q.where(Employee.current_client_id == current_user.client_id)
    elif client_id:
        q = q.where(Employee.current_client_id == client_id)

    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(Employee.id == current_user.employee_id)

    if worksite_id:
        q = q.where(Employee.current_worksite_id == worksite_id)
    if status:
        q = q.where(Employee.status == status)
    if search:
        like = f"%{search.strip()}%"
        q = q.where(
            (Employee.full_name.ilike(like))
            | (Employee.employee_code.ilike(like))
            | (Employee.mobile.ilike(like))
            | (Employee.designation.ilike(like))
        )

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = (
        await db.execute(
            q.order_by(Employee.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    ).scalars().all()

    clients_map = {
        c.id: c.trade_name
        for c in (
            await db.execute(select(Client).where(Client.organization_id == current_user.organization_id))
        ).scalars().all()
    }
    sites_map = {
        w.id: w.name
        for w in (
            await db.execute(select(Worksite).where(Worksite.organization_id == current_user.organization_id))
        ).scalars().all()
    }

    return PaginatedResponse(
        items=[
            _to_response(
                e,
                client_name=clients_map.get(e.current_client_id) if e.current_client_id else None,
                worksite_name=sites_map.get(e.current_worksite_id) if e.current_worksite_id else None,
            )
            for e in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )


@router.post("", response_model=EmployeeResponse, status_code=201)
async def create_employee(
    payload: EmployeeCreate,
    current_user: CurrentUser = Depends(require_permissions("employees:create")),
    db: AsyncSession = Depends(get_db),
):
    code = payload.employee_code
    if not code:
        cnt = (
            await db.execute(
                select(func.count()).select_from(Employee).where(Employee.organization_id == current_user.organization_id)
            )
        ).scalar_one()
        code = f"EMP-{cnt + 1001:04d}"

    dup = (
        await db.execute(
            select(Employee).where(
                Employee.organization_id == current_user.organization_id,
                Employee.employee_code == code,
            )
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"Employee code '{code}' already exists")

    aadhaar_digits = "".join(c for c in (payload.aadhaar_number or "") if c.isdigit())
    emp = Employee(
        organization_id=current_user.organization_id,
        employee_code=code,
        full_name=payload.full_name,
        gender=payload.gender,
        date_of_birth=payload.date_of_birth,
        mobile=payload.mobile,
        email=payload.email,
        residential_address=payload.residential_address,
        emergency_contact=payload.emergency_contact,
        joining_date=payload.joining_date,
        employment_type=payload.employment_type,
        department=payload.department,
        designation=payload.designation,
        skill_category=payload.skill_category,
        experience_years=payload.experience_years,
        aadhaar_encrypted=encrypt_sensitive(payload.aadhaar_number),
        aadhaar_last4=aadhaar_digits[-4:] if len(aadhaar_digits) >= 4 else None,
        pan_number=payload.pan_number,
        uan_number=payload.uan_number,
        esic_ip_number=payload.esic_ip_number,
        pf_eligible=payload.pf_eligible,
        esi_eligible=payload.esi_eligible,
        current_client_id=payload.current_client_id,
        current_worksite_id=payload.current_worksite_id,
        status=payload.status,
    )
    db.add(emp)
    await db.flush()

    if payload.bank_name and payload.ifsc_code and payload.bank_account_number:
        db.add(
            EmployeeBankDetail(
                organization_id=current_user.organization_id,
                employee_id=emp.id,
                bank_name=payload.bank_name,
                ifsc_code=payload.ifsc_code,
                account_number_encrypted=encrypt_sensitive(payload.bank_account_number) or "",
                account_last4=payload.bank_account_number[-4:],
            )
        )

    db.add(
        EmployeeSkill(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            skill_name=payload.skill_category,
            proficiency_level=4,
            certified=True,
        )
    )
    db.add(
        EmploymentHistory(
            organization_id=current_user.organization_id,
            employee_id=emp.id,
            event_type="hired",
            description=f"Joined as {payload.designation}",
            effective_date=payload.joining_date,
        )
    )

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="employee.created",
        entity_type="employee",
        entity_id=str(emp.id),
        new_value={"employee_code": emp.employee_code, "full_name": emp.full_name},
    )
    return _to_response(emp)


@router.get("/{employee_id}", response_model=EmployeeResponse)
async def get_employee(
    employee_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("employees:view")),
    db: AsyncSession = Depends(get_db),
):
    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.organization_id == current_user.organization_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")
    if current_user.client_id and emp.current_client_id != current_user.client_id:
        raise ForbiddenError("Cannot view employee not deployed to your organization")
    if current_user.is_employee_only() and current_user.employee_id != emp.id:
        raise ForbiddenError("Cannot view another employee's profile")

    bank = (
        await db.execute(select(EmployeeBankDetail).where(EmployeeBankDetail.employee_id == emp.id))
    ).scalar_one_or_none()
    return _to_response(emp, bank_last4=bank.account_last4 if bank else None)


@router.get("/{employee_id}/sensitive", response_model=dict)
async def get_employee_sensitive_details(
    employee_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("employees:view_sensitive")),
    db: AsyncSession = Depends(get_db),
):
    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.organization_id == current_user.organization_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")
    bank = (
        await db.execute(select(EmployeeBankDetail).where(EmployeeBankDetail.employee_id == emp.id))
    ).scalar_one_or_none()

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="employee.sensitive_viewed",
        entity_type="employee",
        entity_id=str(emp.id),
    )
    return {
        "employee_id": str(emp.id),
        "aadhaar_number": decrypt_sensitive(emp.aadhaar_encrypted),
        "pan_number": emp.pan_number,
        "bank_name": bank.bank_name if bank else None,
        "ifsc_code": bank.ifsc_code if bank else None,
        "bank_account_number": decrypt_sensitive(bank.account_number_encrypted) if bank else None,
    }


@router.patch("/{employee_id}", response_model=EmployeeResponse)
async def update_employee(
    employee_id: UUID,
    payload: EmployeeUpdate,
    current_user: CurrentUser = Depends(require_permissions("employees:edit")),
    db: AsyncSession = Depends(get_db),
):
    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")

    prev = {"status": emp.status, "designation": emp.designation}
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(emp, k, v)

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="employee.updated",
        entity_type="employee",
        entity_id=str(emp.id),
        previous_value=prev,
        new_value={"status": emp.status, "designation": emp.designation},
    )
    return _to_response(emp)


@router.get("/{employee_id}/id-card.pdf")
async def download_id_card_pdf(
    employee_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("employees:view")),
    db: AsyncSession = Depends(get_db),
):
    emp = (
        await db.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not emp:
        raise NotFoundError("Employee not found")
    org = (
        await db.execute(select(Organization).where(Organization.id == current_user.organization_id))
    ).scalar_one()
    site_name = "Agency Pool"
    if emp.current_worksite_id:
        ws = (await db.execute(select(Worksite).where(Worksite.id == emp.current_worksite_id))).scalar_one_or_none()
        if ws:
            site_name = ws.name

    pdf_bytes = generate_employee_id_card_pdf(
        {
            "organization_name": org.name,
            "full_name": emp.full_name,
            "designation": emp.designation,
            "employee_code": emp.employee_code,
            "worksite_name": site_name,
            "emergency_contact": emp.emergency_contact or emp.mobile,
            "qr_payload": f"EMP:{emp.id}:{emp.employee_code}",
        }
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{emp.employee_code}_id_card.pdf"'},
    )


@router.post("/bulk-import-csv", response_model=MessageResponse)
async def bulk_import_employees_csv(
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_permissions("employees:create")),
    db: AsyncSession = Depends(get_db),
):
    raw = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(StringIO(raw))
    created = 0
    cnt = (
        await db.execute(
            select(func.count()).select_from(Employee).where(Employee.organization_id == current_user.organization_id)
        )
    ).scalar_one()

    for row in reader:
        full_name = (row.get("full_name") or "").strip()
        mobile = (row.get("mobile") or "").strip()
        if not full_name or not mobile:
            continue
        cnt += 1
        code = (row.get("employee_code") or f"EMP-{cnt + 1000:04d}").strip()
        emp = Employee(
            organization_id=current_user.organization_id,
            employee_code=code,
            full_name=full_name,
            mobile=mobile,
            email=(row.get("email") or None),
            joining_date=date.today(),
            designation=(row.get("designation") or "Associate").strip(),
            skill_category=(row.get("skill_category") or "General").strip(),
            status="active",
        )
        db.add(emp)
        created += 1

    await db.flush()
    return MessageResponse(message=f"Successfully imported {created} employees")
