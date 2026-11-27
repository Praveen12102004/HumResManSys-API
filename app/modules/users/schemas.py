from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class RoleResponse(BaseModel):
    id: UUID
    code: str
    name: str
    description: str | None = None
    permissions_json: list[str]
    is_system: bool


class RoleCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    permissions_json: list[str] = Field(default_factory=list)


class RoleUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    permissions_json: list[str] | None = None


class UserCreateRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    mobile: str | None = None
    password: str = Field(min_length=8, max_length=128)
    role_codes: list[str] = Field(min_length=1)
    client_id: UUID | None = None
    employee_id: UUID | None = None


class UserRolesUpdateRequest(BaseModel):
    role_codes: list[str] = Field(min_length=1)
    reason: str | None = Field(default=None, max_length=500)


class UserResponse(BaseModel):
    id: UUID
    email: str
    full_name: str
    mobile: str | None = None
    is_active: bool
    mfa_enabled: bool
    client_id: UUID | None = None
    employee_id: UUID | None = None
    roles: list[str] = []
    last_login_at: datetime | None = None


class AuditLogResponse(BaseModel):
    id: UUID
    actor_email: str | None = None
    action: str
    entity_type: str
    entity_id: str | None = None
    previous_value: dict | None = None
    new_value: dict | None = None
    reason: str | None = None
    ip_address: str | None = None
    created_at: datetime
