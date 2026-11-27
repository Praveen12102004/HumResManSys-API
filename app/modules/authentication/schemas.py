from uuid import UUID

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=6, max_length=128)
    totp_code: str | None = Field(default=None, max_length=10)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20)


class TokenUserSummary(BaseModel):
    id: UUID
    organization_id: UUID
    email: str
    full_name: str
    roles: list[str]
    permissions: list[str]
    portal_type: str
    client_id: UUID | None = None
    employee_id: UUID | None = None
    mfa_enabled: bool = False


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: TokenUserSummary


class TOTPSetupResponse(BaseModel):
    secret: str
    provisioning_uri: str


class TOTPVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)
