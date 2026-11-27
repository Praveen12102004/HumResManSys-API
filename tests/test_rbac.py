from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import ROLE_PERMISSION_MAP
from app.core.security import encrypt_sensitive, hash_password
from app.modules.clients.models import Client
from app.modules.employees.models import Employee, EmployeeBankDetail
from app.modules.organizations.models import Organization
from app.modules.users.models import AuditLog, Role, User, UserRole


@pytest.mark.asyncio
async def test_rbac_matrix_escalation_and_sensitive_pii(
    client: AsyncClient, db_session: AsyncSession
):
    org = Organization(name="RBAC Corp", slug="rbac-corp")
    db_session.add(org)
    await db_session.flush()

    roles = {}
    for code, perms in ROLE_PERMISSION_MAP.items():
        r = Role(organization_id=org.id, code=code, name=code.replace("_", " ").title(), permissions_json=perms)
        db_session.add(r)
        roles[code] = r
    await db_session.flush()

    cl = Client(organization_id=org.id, code="RCL", legal_name="RBAC Client Ltd", trade_name="RBAC Client")
    db_session.add(cl)
    await db_session.flush()

    emp = Employee(
        organization_id=org.id,
        employee_code="RB-001",
        full_name="Sensitive Test Worker",
        mobile="9876543210",
        joining_date=date(2026, 1, 1),
        designation="Operator",
        skill_category="Welding",
        aadhaar_encrypted=encrypt_sensitive("123456789012"),
        aadhaar_last4="9012",
        current_client_id=cl.id,
    )
    db_session.add(emp)
    await db_session.flush()
    db_session.add(
        EmployeeBankDetail(
            organization_id=org.id,
            employee_id=emp.id,
            bank_name="HDFC Bank",
            ifsc_code="HDFC0000123",
            account_number_encrypted=encrypt_sensitive("5010099887766") or "",
            account_last4="7766",
        )
    )

    users_spec = [
        ("owner@rbac.in", "agency_owner", None),
        ("hr@rbac.in", "hr_manager", None),
        ("sup@rbac.in", "site_supervisor", None),
        ("cfin@rbac.in", "client_finance_viewer", cl.id),
    ]
    for email, rcode, cl_id in users_spec:
        u = User(
            organization_id=org.id,
            email=email,
            full_name=rcode,
            password_hash=hash_password("RbacPass@123"),
            client_id=cl_id,
        )
        db_session.add(u)
        await db_session.flush()
        db_session.add(UserRole(user_id=u.id, role_id=roles[rcode].id))
    await db_session.commit()

    async def headers_for(email: str) -> dict[str, str]:
        res = await client.post("/api/v1/auth/login", json={"email": email, "password": "RbacPass@123"})
        assert res.status_code == 200
        return {"Authorization": f"Bearer {res.json()['access_token']}"}

    h_owner = await headers_for("owner@rbac.in")
    h_hr = await headers_for("hr@rbac.in")
    h_sup = await headers_for("sup@rbac.in")
    h_cfin = await headers_for("cfin@rbac.in")

    # 1. Cross-role endpoint enforcement
    assert (await client.get("/api/v1/payroll/periods", headers=h_sup)).status_code == 403
    assert (await client.get("/api/v1/finance/invoices", headers=h_sup)).status_code == 403
    assert (await client.get("/api/v1/employees", headers=h_cfin)).status_code == 403
    assert (await client.get("/api/v1/finance/invoices", headers=h_cfin)).status_code == 200

    # 2. Sensitive PII endpoint: allowed for HR Manager, forbidden for Site Supervisor
    sup_pii = await client.get(f"/api/v1/employees/{emp.id}/sensitive", headers=h_sup)
    assert sup_pii.status_code == 403

    hr_pii = await client.get(f"/api/v1/employees/{emp.id}/sensitive", headers=h_hr)
    assert hr_pii.status_code == 200
    assert hr_pii.json()["aadhaar_number"] == "123456789012"
    assert hr_pii.json()["bank_account_number"] == "5010099887766"

    # 3. Custom role creation, permission update, and system role delete protection
    custom_res = await client.post(
        "/api/v1/admin/roles",
        headers=h_owner,
        json={
            "code": "regional_auditor",
            "name": "Regional Auditor",
            "permissions_json": ["dashboard:view", "audit:view"],
        },
    )
    assert custom_res.status_code == 201
    custom_role_id = custom_res.json()["id"]

    # System role cannot be deleted
    del_sys = await client.delete(f"/api/v1/admin/roles/{roles['site_supervisor'].id}", headers=h_owner)
    assert del_sys.status_code == 422

    # 4. Privilege escalation check: HR Manager cannot create owner or grant roles:manage
    hr_create_owner = await client.post(
        "/api/v1/admin/users",
        headers=h_hr,
        json={
            "email": "rogue@rbac.in",
            "full_name": "Rogue User",
            "password": "Password123!",
            "role_codes": ["agency_owner"],
        },
    )
    assert hr_create_owner.status_code == 403

    # 5. Owner creates user, updates their roles to custom role, and verifies audit log
    new_u = await client.post(
        "/api/v1/admin/users",
        headers=h_owner,
        json={
            "email": "auditor@rbac.in",
            "full_name": "Org Auditor",
            "password": "Password123!",
            "role_codes": ["hr_executive"],
        },
    )
    assert new_u.status_code == 201
    new_uid = new_u.json()["id"]

    upd_roles = await client.put(
        f"/api/v1/admin/users/{new_uid}/roles",
        headers=h_owner,
        json={"role_codes": ["regional_auditor"], "reason": "Assigned audit duties"},
    )
    assert upd_roles.status_code == 200
    assert upd_roles.json()["roles"] == ["regional_auditor"]

    # Re-assign back so custom role can be deleted cleanly
    await client.put(
        f"/api/v1/admin/users/{new_uid}/roles",
        headers=h_owner,
        json={"role_codes": ["hr_executive"]},
    )
    del_custom = await client.delete(f"/api/v1/admin/roles/{custom_role_id}", headers=h_owner)
    assert del_custom.status_code == 200

    # Verify audit trail captured sensitive PII view & role changes
    logs = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.organization_id == org.id)
        )
    ).scalars().all()
    actions = {lg.action for lg in logs}
    assert "employee.sensitive_viewed" in actions
    assert "role.created" in actions
    assert "user.roles_updated" in actions
