from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from app.core.permissions import ALL_PERMISSIONS, CurrentUser
from app.core.security import hash_password
from app.modules.users.models import AuditLog, Role, User, UserRole
from app.modules.users.schemas import (
    AuditLogResponse,
    RoleCreateRequest,
    RoleResponse,
    RoleUpdateRequest,
    UserCreateRequest,
    UserResponse,
    UserRolesUpdateRequest,
)
from app.shared.audit import record_audit_log
from app.shared.schemas import MessageResponse, PaginatedResponse

router = APIRouter(prefix="/admin", tags=["Users, Roles & Audit"])

PROTECTED_SUPER_ROLES = {"platform_super_admin", "agency_owner"}


def _is_top_owner(user: CurrentUser) -> bool:
    return any(r in PROTECTED_SUPER_ROLES for r in user.roles)


def _validate_permissions_and_escalation(user: CurrentUser, perms: list[str]) -> list[str]:
    unknown = [p for p in perms if p not in ALL_PERMISSIONS]
    if unknown:
        raise BusinessRuleError(f"Unknown permission(s): {', '.join(unknown)}")
    if not _is_top_owner(user):
        missing = [p for p in perms if not user.has_permission(p)]
        if missing:
            raise ForbiddenError(f"Cannot grant permissions you do not hold: {', '.join(missing)}")
    return sorted(set(perms))


def _guard_role_assignment_escalation(user: CurrentUser, role_codes: list[str]) -> None:
    if not _is_top_owner(user) and any(rc in PROTECTED_SUPER_ROLES for rc in role_codes):
        raise ForbiddenError("Only Agency Owner or Super Admin can assign owner-level roles")


@router.get("/permissions", response_model=list[str])
async def list_all_permissions(
    _user: CurrentUser = Depends(require_permissions("users:view")),
):
    return ALL_PERMISSIONS


@router.get("/roles", response_model=list[RoleResponse])
async def list_roles(
    current_user: CurrentUser = Depends(require_permissions("users:view")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Role).where(Role.organization_id == current_user.organization_id).order_by(Role.name)
    )
    return [
        RoleResponse(
            id=r.id,
            code=r.code,
            name=r.name,
            description=r.description,
            permissions_json=r.permissions_json,
            is_system=r.is_system,
        )
        for r in res.scalars().all()
    ]


@router.post("/roles", response_model=RoleResponse, status_code=201)
async def create_role(
    payload: RoleCreateRequest,
    current_user: CurrentUser = Depends(require_permissions("roles:manage")),
    db: AsyncSession = Depends(get_db),
):
    dup = (
        await db.execute(
            select(Role).where(Role.organization_id == current_user.organization_id, Role.code == payload.code)
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"Role code '{payload.code}' already exists")

    clean_perms = _validate_permissions_and_escalation(current_user, payload.permissions_json)
    role = Role(
        organization_id=current_user.organization_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        permissions_json=clean_perms,
        is_system=False,
    )
    db.add(role)
    await db.flush()
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="role.created",
        entity_type="role",
        entity_id=str(role.id),
        new_value={"code": role.code, "permissions": clean_perms},
    )
    return RoleResponse(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        permissions_json=role.permissions_json,
        is_system=role.is_system,
    )


@router.patch("/roles/{role_id}", response_model=RoleResponse)
async def update_role(
    role_id: UUID,
    payload: RoleUpdateRequest,
    current_user: CurrentUser = Depends(require_permissions("roles:manage")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Role).where(Role.id == role_id, Role.organization_id == current_user.organization_id)
    )
    role = res.scalar_one_or_none()
    if not role:
        raise NotFoundError("Role not found")
    if role.code in PROTECTED_SUPER_ROLES and not _is_top_owner(current_user):
        raise ForbiddenError("Only Agency Owner or Super Admin can modify protected owner roles")

    prev = {"name": role.name, "permissions": role.permissions_json}
    if payload.name is not None:
        role.name = payload.name
    if payload.description is not None:
        role.description = payload.description
    if payload.permissions_json is not None:
        role.permissions_json = _validate_permissions_and_escalation(current_user, payload.permissions_json)

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="role.permissions_updated",
        entity_type="role",
        entity_id=str(role.id),
        previous_value=prev,
        new_value={"name": role.name, "permissions": role.permissions_json},
    )
    return RoleResponse(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        permissions_json=role.permissions_json,
        is_system=role.is_system,
    )


@router.delete("/roles/{role_id}", response_model=MessageResponse)
async def delete_custom_role(
    role_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("roles:manage")),
    db: AsyncSession = Depends(get_db),
):
    role = (
        await db.execute(
            select(Role).where(Role.id == role_id, Role.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not role:
        raise NotFoundError("Role not found")
    if role.is_system:
        raise BusinessRuleError("System built-in roles cannot be deleted")

    assigned_count = (
        await db.execute(select(func.count()).select_from(UserRole).where(UserRole.role_id == role.id))
    ).scalar_one()
    if assigned_count > 0:
        raise ConflictError("Reassign users before deleting this role")

    await db.delete(role)
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="role.deleted",
        entity_type="role",
        entity_id=str(role.id),
        previous_value={"code": role.code},
    )
    return MessageResponse(message=f"Deleted custom role '{role.name}'")


@router.get("/users", response_model=PaginatedResponse[UserResponse])
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("users:view")),
    db: AsyncSession = Depends(get_db),
):
    base_q = select(User).where(
        User.organization_id == current_user.organization_id, User.deleted_at.is_(None)
    )
    if search:
        like = f"%{search.strip()}%"
        base_q = base_q.where((User.full_name.ilike(like)) | (User.email.ilike(like)))

    total = (await db.execute(select(func.count()).select_from(base_q.subquery()))).scalar_one()
    rows = (
        await db.execute(
            base_q.order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    ).scalars().all()

    items: list[UserResponse] = []
    for u in rows:
        role_rows = (
            await db.execute(
                select(Role.code)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == u.id)
            )
        ).scalars().all()
        items.append(
            UserResponse(
                id=u.id,
                email=u.email,
                full_name=u.full_name,
                mobile=u.mobile,
                is_active=u.is_active,
                mfa_enabled=u.mfa_enabled,
                client_id=u.client_id,
                employee_id=u.employee_id,
                roles=list(role_rows),
                last_login_at=u.last_login_at,
            )
        )

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )


@router.post("/users", response_model=UserResponse, status_code=201)
async def create_user(
    payload: UserCreateRequest,
    current_user: CurrentUser = Depends(require_permissions("users:manage")),
    db: AsyncSession = Depends(get_db),
):
    _guard_role_assignment_escalation(current_user, payload.role_codes)

    existing = (
        await db.execute(
            select(User).where(
                User.organization_id == current_user.organization_id,
                User.email == payload.email.lower().strip(),
                User.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise ConflictError("A user with this email already exists in your organization")

    roles_res = (
        await db.execute(
            select(Role).where(
                Role.organization_id == current_user.organization_id,
                Role.code.in_(payload.role_codes),
            )
        )
    ).scalars().all()
    if len(roles_res) != len(set(payload.role_codes)):
        raise NotFoundError("One or more specified roles were not found")

    user = User(
        organization_id=current_user.organization_id,
        email=payload.email.lower().strip(),
        mobile=payload.mobile,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        client_id=payload.client_id,
        employee_id=payload.employee_id,
    )
    db.add(user)
    await db.flush()

    for r in roles_res:
        db.add(UserRole(user_id=user.id, role_id=r.id))

    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="user.created",
        entity_type="user",
        entity_id=str(user.id),
        new_value={"email": user.email, "roles": [r.code for r in roles_res]},
    )

    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        mobile=user.mobile,
        is_active=user.is_active,
        mfa_enabled=user.mfa_enabled,
        client_id=user.client_id,
        employee_id=user.employee_id,
        roles=[r.code for r in roles_res],
        last_login_at=user.last_login_at,
    )


@router.put("/users/{user_id}/roles", response_model=UserResponse)
async def update_user_roles(
    user_id: UUID,
    payload: UserRolesUpdateRequest,
    current_user: CurrentUser = Depends(require_permissions("users:manage")),
    db: AsyncSession = Depends(get_db),
):
    _guard_role_assignment_escalation(current_user, payload.role_codes)

    user = (
        await db.execute(
            select(User).where(
                User.id == user_id,
                User.organization_id == current_user.organization_id,
                User.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not user:
        raise NotFoundError("User not found")

    prev_roles = list(
        (
            await db.execute(
                select(Role.code).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id)
            )
        ).scalars().all()
    )
    if any(r in PROTECTED_SUPER_ROLES for r in prev_roles) and not _is_top_owner(current_user):
        raise ForbiddenError("Only Agency Owner or Super Admin can modify an owner-level user's roles")

    new_roles = (
        await db.execute(
            select(Role).where(
                Role.organization_id == current_user.organization_id,
                Role.code.in_(payload.role_codes),
            )
        )
    ).scalars().all()
    if len(new_roles) != len(set(payload.role_codes)):
        raise NotFoundError("One or more specified roles were not found")

    await db.execute(delete(UserRole).where(UserRole.user_id == user.id))
    for r in new_roles:
        db.add(UserRole(user_id=user.id, role_id=r.id))

    new_codes = [r.code for r in new_roles]
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="user.roles_updated",
        entity_type="user",
        entity_id=str(user.id),
        previous_value={"roles": prev_roles},
        new_value={"roles": new_codes},
        reason=payload.reason,
    )

    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        mobile=user.mobile,
        is_active=user.is_active,
        mfa_enabled=user.mfa_enabled,
        client_id=user.client_id,
        employee_id=user.employee_id,
        roles=new_codes,
        last_login_at=user.last_login_at,
    )


@router.patch("/users/{user_id}/toggle-active", response_model=MessageResponse)
async def toggle_user_active(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("users:manage")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(User).where(User.id == user_id, User.organization_id == current_user.organization_id)
    )
    user = res.scalar_one_or_none()
    if not user:
        raise NotFoundError("User not found")
    if user.id == current_user.id:
        raise BusinessRuleError("You cannot deactivate your own active session account")
    user.is_active = not user.is_active
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="user.status_changed",
        entity_type="user",
        entity_id=str(user.id),
        new_value={"is_active": user.is_active},
    )
    return MessageResponse(message=f"User {'activated' if user.is_active else 'deactivated'}")


@router.get("/audit-logs", response_model=PaginatedResponse[AuditLogResponse])
async def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    action: str | None = None,
    entity_type: str | None = None,
    current_user: CurrentUser = Depends(require_permissions("audit:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(AuditLog).where(AuditLog.organization_id == current_user.organization_id)
    if action:
        q = q.where(AuditLog.action.ilike(f"%{action}%"))
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = (
        await db.execute(q.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    ).scalars().all()

    return PaginatedResponse(
        items=[
            AuditLogResponse(
                id=r.id,
                actor_email=r.actor_email,
                action=r.action,
                entity_type=r.entity_type,
                entity_id=r.entity_id,
                previous_value=r.previous_value,
                new_value=r.new_value,
                reason=r.reason,
                ip_address=r.ip_address,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)),
    )
