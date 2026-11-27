from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_client_ip, get_current_user
from app.core.exceptions import UnauthorizedError
from app.core.permissions import CurrentUser
from app.core.rate_limit import enforce_auth_rate_limit
from app.modules.authentication.schemas import (
    AuthTokenResponse,
    ChangePasswordRequest,
    LoginRequest,
    RefreshRequest,
    TokenUserSummary,
    TOTPSetupResponse,
    TOTPVerifyRequest,
)
from app.modules.authentication.service import (
    authenticate_user,
    change_user_password,
    confirm_totp_for_user,
    revoke_refresh_token,
    rotate_refresh_token,
    setup_totp_for_user,
)
from app.modules.users.models import User
from app.shared.schemas import MessageResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=AuthTokenResponse, dependencies=[Depends(enforce_auth_rate_limit)])
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    return await authenticate_user(
        db,
        email=payload.email,
        password=payload.password,
        totp_code=payload.totp_code,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )


@router.post("/refresh", response_model=AuthTokenResponse, dependencies=[Depends(enforce_auth_rate_limit)])
async def refresh(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    return await rotate_refresh_token(
        db,
        raw_refresh_token=payload.refresh_token,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    await revoke_refresh_token(db, payload.refresh_token)
    return MessageResponse(message="Logged out successfully")


@router.get("/me", response_model=TokenUserSummary)
async def get_me(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(User).where(User.id == current_user.id))
    user = res.scalar_one()
    return TokenUserSummary(
        id=current_user.id,
        organization_id=current_user.organization_id,
        email=current_user.email,
        full_name=current_user.full_name,
        roles=current_user.roles,
        permissions=sorted(current_user.permissions),
        portal_type=current_user.portal_type,
        client_id=current_user.client_id,
        employee_id=current_user.employee_id,
        mfa_enabled=user.mfa_enabled,
    )


@router.post("/mfa/setup", response_model=TOTPSetupResponse)
async def mfa_setup(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    secret, uri = await setup_totp_for_user(db, current_user.id)
    return TOTPSetupResponse(secret=secret, provisioning_uri=uri)


@router.post("/mfa/verify", response_model=MessageResponse)
async def mfa_verify(
    payload: TOTPVerifyRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ok = await confirm_totp_for_user(db, current_user.id, payload.code)
    if not ok:
        raise UnauthorizedError("Invalid TOTP verification code")
    return MessageResponse(message="MFA enabled successfully")


@router.post("/change-password", response_model=MessageResponse)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ok = await change_user_password(db, current_user.id, payload.current_password, payload.new_password)
    if not ok:
        raise UnauthorizedError("Current password is incorrect")
    return MessageResponse(message="Password updated successfully")
