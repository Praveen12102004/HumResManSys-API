from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pyotp
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.core.permissions import CLIENT_ROLES, ROLE_PERMISSION_MAP
from app.core.security import (
    create_access_token,
    decrypt_sensitive,
    encrypt_sensitive,
    generate_refresh_token,
    generate_totp_secret,
    hash_password,
    hash_token,
    verify_password,
    verify_totp_code,
)
from app.modules.authentication.schemas import AuthTokenResponse, TokenUserSummary
from app.modules.users.models import RefreshToken, Role, User, UserRole
from app.shared.audit import record_audit_log


async def _load_user_roles_and_perms(db: AsyncSession, user: User) -> tuple[list[str], list[str], str]:
    result = await db.execute(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    )
    roles = result.scalars().all()
    role_codes = [r.code for r in roles]
    perms: set[str] = set()
    for r in roles:
        if r.permissions_json:
            perms.update(r.permissions_json)
        elif r.code in ROLE_PERMISSION_MAP:
            perms.update(ROLE_PERMISSION_MAP[r.code])

    portal_type = "agency"
    if user.client_id is not None or any(rc in CLIENT_ROLES for rc in role_codes):
        portal_type = "client"
    elif role_codes == ["employee"]:
        portal_type = "employee"
    return role_codes, sorted(perms), portal_type


async def authenticate_user(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    totp_code: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthTokenResponse:
    settings = get_settings()
    ident = email.lower().strip()
    result = await db.execute(
        select(User).where(
            (User.email == ident)
            | (User.email == f"{ident}@pravworkforce.in")
            | (User.full_name.ilike(ident)),
            User.deleted_at.is_(None),
        )
    )
    user = result.scalars().first()

    if not user or not user.is_active:
        raise UnauthorizedError("Invalid email or password")

    if not verify_password(password, user.password_hash):
        user.failed_login_attempts += 1
        await record_audit_log(
            db,
            organization_id=user.organization_id,
            actor_user_id=user.id,
            actor_email=user.email,
            action="auth.login_failed",
            entity_type="user",
            entity_id=str(user.id),
            ip_address=ip_address,
        )
        raise UnauthorizedError("Invalid email or password")

    if user.mfa_enabled:
        secret = decrypt_sensitive(user.mfa_secret_enc)
        if not totp_code or not secret or not verify_totp_code(secret, totp_code):
            raise UnauthorizedError("Valid MFA verification code required")

    user.failed_login_attempts = 0
    user.last_login_at = datetime.now(UTC)

    role_codes, perms, portal_type = await _load_user_roles_and_perms(db, user)
    access_token = create_access_token(
        subject=str(user.id),
        organization_id=str(user.organization_id),
        roles=role_codes,
        extra_claims={"portal": portal_type},
    )
    raw_refresh = generate_refresh_token()
    family_id = uuid4()
    db.add(
        RefreshToken(
            organization_id=user.organization_id,
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            family_id=family_id,
            expires_at=datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
            user_agent=user_agent,
            ip_address=ip_address,
        )
    )
    await record_audit_log(
        db,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        actor_email=user.email,
        action="auth.login_success",
        entity_type="user",
        entity_id=str(user.id),
        ip_address=ip_address,
    )

    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in_seconds=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=TokenUserSummary(
            id=user.id,
            organization_id=user.organization_id,
            email=user.email,
            full_name=user.full_name,
            roles=role_codes,
            permissions=perms,
            portal_type=portal_type,
            client_id=user.client_id,
            employee_id=user.employee_id,
            mfa_enabled=user.mfa_enabled,
        ),
    )


async def rotate_refresh_token(
    db: AsyncSession,
    *,
    raw_refresh_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthTokenResponse:
    settings = get_settings()
    token_hash = hash_token(raw_refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    token_row = result.scalar_one_or_none()
    if not token_row:
        raise UnauthorizedError("Invalid refresh token")

    now = datetime.now(UTC)
    if token_row.revoked_at is not None:
        # Token reuse detected: revoke entire family
        family_rows = await db.execute(
            select(RefreshToken).where(RefreshToken.family_id == token_row.family_id)
        )
        for row in family_rows.scalars().all():
            row.revoked_at = now
        raise UnauthorizedError("Refresh token reuse detected; session revoked")

    expires_at = token_row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at < now:
        raise UnauthorizedError("Refresh token expired")

    token_row.revoked_at = now

    user_res = await db.execute(
        select(User).where(User.id == token_row.user_id, User.is_active.is_(True), User.deleted_at.is_(None))
    )
    user = user_res.scalar_one_or_none()
    if not user:
        raise UnauthorizedError("User inactive")

    role_codes, perms, portal_type = await _load_user_roles_and_perms(db, user)
    access_token = create_access_token(
        subject=str(user.id),
        organization_id=str(user.organization_id),
        roles=role_codes,
        extra_claims={"portal": portal_type},
    )
    new_raw = generate_refresh_token()
    db.add(
        RefreshToken(
            organization_id=user.organization_id,
            user_id=user.id,
            token_hash=hash_token(new_raw),
            family_id=token_row.family_id,
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
            user_agent=user_agent,
            ip_address=ip_address,
        )
    )

    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=new_raw,
        expires_in_seconds=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=TokenUserSummary(
            id=user.id,
            organization_id=user.organization_id,
            email=user.email,
            full_name=user.full_name,
            roles=role_codes,
            permissions=perms,
            portal_type=portal_type,
            client_id=user.client_id,
            employee_id=user.employee_id,
            mfa_enabled=user.mfa_enabled,
        ),
    )


async def revoke_refresh_token(db: AsyncSession, raw_refresh_token: str) -> None:
    token_hash = hash_token(raw_refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    row = result.scalar_one_or_none()
    if row and row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)


async def setup_totp_for_user(db: AsyncSession, user_id: UUID) -> tuple[str, str]:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one()
    secret = generate_totp_secret()
    user.mfa_secret_enc = encrypt_sensitive(secret)
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="TamilNex HRMS")
    return secret, uri


async def confirm_totp_for_user(db: AsyncSession, user_id: UUID, code: str) -> bool:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one()
    secret = decrypt_sensitive(user.mfa_secret_enc)
    if not secret or not verify_totp_code(secret, code):
        return False
    user.mfa_enabled = True
    return True


async def change_user_password(
    db: AsyncSession, user_id: UUID, current_password: str, new_password: str
) -> bool:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one()
    if not verify_password(current_password, user.password_hash):
        return False
    user.password_hash = hash_password(new_password)
    return True
