from collections.abc import Callable
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db, set_pg_tenant_context
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.permissions import ROLE_PERMISSION_MAP, CurrentUser
from app.core.security import decode_access_token
from app.modules.users.models import Role, User, UserRole

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    if not credentials or not credentials.credentials:
        raise UnauthorizedError("Missing authentication token")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid authentication token") from exc

    if payload.get("type") != "access":
        raise UnauthorizedError("Invalid token type")

    user_id = UUID(payload["sub"])
    org_id = UUID(payload["org"])

    result = await db.execute(
        select(User).where(
            User.id == user_id,
            User.organization_id == org_id,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise UnauthorizedError("User account is inactive or not found")

    await set_pg_tenant_context(db, org_id)

    # Load effective roles & permissions from DB
    role_rows = await db.execute(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    )
    roles = role_rows.scalars().all()
    role_codes = [r.code for r in roles]
    effective_permissions: set[str] = set()
    for r in roles:
        if r.permissions_json:
            effective_permissions.update(r.permissions_json)
        elif r.code in ROLE_PERMISSION_MAP:
            effective_permissions.update(ROLE_PERMISSION_MAP[r.code])

    portal_type = "agency"
    if user.client_id is not None:
        portal_type = "client"
    elif role_codes == ["employee"]:
        portal_type = "employee"

    return CurrentUser(
        id=user.id,
        organization_id=user.organization_id,
        email=user.email,
        full_name=user.full_name,
        roles=role_codes,
        permissions=effective_permissions,
        client_id=user.client_id,
        employee_id=user.employee_id,
        portal_type=portal_type,
    )


def require_permissions(*required: str) -> Callable[..., CurrentUser]:
    async def dependency(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        for perm in required:
            if not current_user.has_permission(perm):
                raise ForbiddenError(f"Missing required permission: {perm}")
        return current_user

    return dependency


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
