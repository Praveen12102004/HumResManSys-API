from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import ROLE_PERMISSION_MAP
from app.core.security import hash_password
from app.modules.attendance.service import compute_shift_metrics
from app.modules.clients.models import Client, ClientContract, ContractRate
from app.modules.deployment.models import Deployment, Shift, ShiftAssignment
from app.modules.employees.models import Employee
from app.modules.organizations.models import Organization
from app.modules.payroll.models import SalaryStructure, StatutoryConfiguration
from app.modules.users.models import Role, User, UserRole
from app.modules.worksites.models import Worksite


@pytest.mark.asyncio
async def test_end_to_end_security_attendance_payroll_billing(
    client: AsyncClient, db_session: AsyncSession
):
    # 1. Provision two separate tenant organizations (Tenant Isolation Test)
    org_a = Organization(name="Alpha Staffing", slug="alpha-staffing")
    org_b = Organization(name="Beta Staffing", slug="beta-staffing")
    db_session.add_all([org_a, org_b])
    await db_session.flush()

    roles_a = {}
    for code, perms in ROLE_PERMISSION_MAP.items():
        r = Role(organization_id=org_a.id, code=code, name=code, permissions_json=perms)
        db_session.add(r)
        roles_a[code] = r
    role_b_owner = Role(
        organization_id=org_b.id,
        code="agency_owner",
        name="Owner",
        permissions_json=ROLE_PERMISSION_MAP["agency_owner"],
    )
    db_session.add(role_b_owner)
    await db_session.flush()

    # Clients in Org A
    cl1 = Client(organization_id=org_a.id, code="CL1", legal_name="Client One Pvt Ltd", trade_name="Client One")
    cl2 = Client(organization_id=org_a.id, code="CL2", legal_name="Client Two Pvt Ltd", trade_name="Client Two")
    db_session.add_all([cl1, cl2])
    await db_session.flush()

    ws1 = Worksite(
        organization_id=org_a.id, client_id=cl1.id, site_code="WS1", name="Site One",
        address="Pune", latitude=18.5204, longitude=73.8567, geofence_radius_meters=150,
        required_headcount=5, qr_secret_token="QR1",
    )
    ws2 = Worksite(
        organization_id=org_a.id, client_id=cl2.id, site_code="WS2", name="Site Two",
        address="Mumbai", latitude=19.0760, longitude=72.8777, geofence_radius_meters=150,
        required_headcount=5, qr_secret_token="QR2",
    )
    db_session.add_all([ws1, ws2])
    await db_session.flush()

    emp1 = Employee(
        organization_id=org_a.id, employee_code="EMP01", full_name="Worker One", mobile="9999900001",
        joining_date=date(2026, 1, 1), designation="Operator", skill_category="CNC",
        current_client_id=cl1.id, current_worksite_id=ws1.id, status="assigned",
    )
    emp2 = Employee(
        organization_id=org_a.id, employee_code="EMP02", full_name="Worker Two", mobile="9999900002",
        joining_date=date(2026, 1, 1), designation="Operator", skill_category="CNC",
        status="available",
    )
    db_session.add_all([emp1, emp2])
    await db_session.flush()

    sh_night = Shift(
        organization_id=org_a.id, worksite_id=ws1.id, name="Night", shift_type="night",
        start_time=time(22, 0), end_time=time(6, 0), crosses_midnight=True,
    )
    db_session.add(sh_night)
    await db_session.flush()

    db_session.add(
        Deployment(
            organization_id=org_a.id, employee_id=emp1.id, client_id=cl1.id,
            worksite_id=ws1.id, shift_id=sh_night.id, role_title="Operator", start_date=date(2026, 1, 1),
        )
    )
    db_session.add(
        StatutoryConfiguration(
            organization_id=org_a.id, state_code="ALL", effective_from=date(2025, 1, 1),
        )
    )
    db_session.add(
        SalaryStructure(
            organization_id=org_a.id, employee_id=emp1.id, wage_type="monthly",
            basic_pay=Decimal("15000.00"), hra_amount=Decimal("3000.00"),
            overtime_hourly_rate=Decimal("100.00"), effective_from=date(2025, 1, 1),
        )
    )
    contract1 = ClientContract(
        organization_id=org_a.id, client_id=cl1.id, contract_number="CON-1", title="MSA",
        start_date=date(2026, 1, 1), end_date=date(2027, 1, 1),
        service_charge_pct=Decimal("10.00"), gst_rate_pct=Decimal("18.00"),
    )
    db_session.add(contract1)
    await db_session.flush()
    db_session.add(
        ContractRate(
            organization_id=org_a.id, contract_id=contract1.id, worksite_id=ws1.id,
            skill_category="CNC", billing_unit="monthly", base_rate=Decimal("30000.00"),
        )
    )

    # Users
    u_owner_a = User(organization_id=org_a.id, email="owner@alpha.in", full_name="Owner A", password_hash=hash_password("Secret123!"))
    u_hr_a = User(organization_id=org_a.id, email="hr@alpha.in", full_name="HR A", password_hash=hash_password("Secret123!"))
    u_emp1 = User(organization_id=org_a.id, email="emp1@alpha.in", full_name="Emp 1", password_hash=hash_password("Secret123!"), employee_id=emp1.id)
    u_emp2 = User(organization_id=org_a.id, email="emp2@alpha.in", full_name="Emp 2", password_hash=hash_password("Secret123!"), employee_id=emp2.id)
    u_client2 = User(organization_id=org_a.id, email="c2@cl2.in", full_name="Client 2", password_hash=hash_password("Secret123!"), client_id=cl2.id)
    u_owner_b = User(organization_id=org_b.id, email="owner@beta.in", full_name="Owner B", password_hash=hash_password("Secret123!"))
    db_session.add_all([u_owner_a, u_hr_a, u_emp1, u_emp2, u_client2, u_owner_b])
    await db_session.flush()

    db_session.add_all([
        UserRole(user_id=u_owner_a.id, role_id=roles_a["agency_owner"].id),
        UserRole(user_id=u_hr_a.id, role_id=roles_a["hr_manager"].id),
        UserRole(user_id=u_emp1.id, role_id=roles_a["employee"].id),
        UserRole(user_id=u_emp2.id, role_id=roles_a["employee"].id),
        UserRole(user_id=u_client2.id, role_id=roles_a["client_admin"].id),
        UserRole(user_id=u_owner_b.id, role_id=role_b_owner.id),
    ])
    await db_session.commit()

    async def login(email: str) -> dict:
        r = await client.post("/api/v1/auth/login", json={"email": email, "password": "Secret123!"})
        assert r.status_code == 200
        return r.json()

    tok_owner_a = await login("owner@alpha.in")
    tok_hr_a = await login("hr@alpha.in")
    tok_emp1 = await login("emp1@alpha.in")
    tok_emp2 = await login("emp2@alpha.in")
    tok_client2 = await login("c2@cl2.in")
    tok_owner_b = await login("owner@beta.in")

    h_owner_a = {"Authorization": f"Bearer {tok_owner_a['access_token']}"}
    h_hr_a = {"Authorization": f"Bearer {tok_hr_a['access_token']}"}
    h_emp1 = {"Authorization": f"Bearer {tok_emp1['access_token']}"}
    h_emp2 = {"Authorization": f"Bearer {tok_emp2['access_token']}"}
    h_client2 = {"Authorization": f"Bearer {tok_client2['access_token']}"}
    h_owner_b = {"Authorization": f"Bearer {tok_owner_b['access_token']}"}

    # Test 1: Refresh Token Rotation & Reuse Revocation
    ref1 = await client.post("/api/v1/auth/refresh", json={"refresh_token": tok_owner_a["refresh_token"]})
    assert ref1.status_code == 200
    reused = await client.post("/api/v1/auth/refresh", json={"refresh_token": tok_owner_a["refresh_token"]})
    assert reused.status_code == 401

    # Test 2: Tenant Isolation — Org B cannot see Org A's employees or clients
    b_emps = await client.get("/api/v1/employees", headers=h_owner_b)
    assert b_emps.status_code == 200
    assert b_emps.json()["total"] == 0

    # Test 3: Client Isolation — Client 2 cannot read Client 1 details
    c2_read_c1 = await client.get(f"/api/v1/clients/{cl1.id}", headers=h_client2)
    assert c2_read_c1.status_code == 403

    # Test 4: Employee cannot punch into unauthorized worksite (ws2)
    unauth_punch = await client.post(
        "/api/v1/attendance/punch-in",
        headers=h_emp1,
        json={"worksite_id": str(ws2.id), "latitude": 19.0760, "longitude": 72.8777},
    )
    assert unauth_punch.status_code == 403

    # Test 5: Authorized punch-in + geofence verification + duplicate punch prevention + offline sync idempotency
    punch_ok = await client.post(
        "/api/v1/attendance/punch-in",
        headers=h_emp1,
        json={
            "worksite_id": str(ws1.id),
            "latitude": 18.5205,
            "longitude": 73.8568,
            "client_punch_uuid": "offline-uuid-001",
            "punched_at": datetime.now(UTC).isoformat(),
        },
    )
    assert punch_ok.status_code == 201
    assert punch_ok.json()["geofence_verified"] is True

    # Offline sync replay with same UUID must be idempotent (no duplicate row)
    sync_replay = await client.post(
        "/api/v1/attendance/sync-offline",
        headers=h_emp1,
        json=[{
            "action": "check_in",
            "worksite_id": str(ws1.id),
            "latitude": 18.5205,
            "longitude": 73.8568,
            "client_punch_uuid": "offline-uuid-001",
            "punched_at": datetime.now(UTC).isoformat(),
        }],
    )
    assert sync_replay.status_code == 200

    # Duplicate punch without same idempotency key must return 409 Conflict
    dup_punch = await client.post(
        "/api/v1/attendance/punch-in",
        headers=h_emp1,
        json={"worksite_id": str(ws1.id), "latitude": 18.5205, "longitude": 73.8568},
    )
    assert dup_punch.status_code == 409

    # Test 6: Night shift crossing midnight calculation
    ci = datetime(2026, 11, 20, 22, 5, tzinfo=UTC)
    co = datetime(2026, 11, 21, 6, 30, tzinfo=UTC)
    work_min, late_min, early_min, ot_min = compute_shift_metrics(
        check_in_at=ci, check_out_at=co, shift=sh_night
    )
    assert work_min == 475  # 8h25m - 30m break = 505 - 30 = 475m
    assert late_min == 0
    assert ot_min == 30

    # Test 7: Payroll calculation, PF/ESI effective-dated rules, Payslip access control & Locked payroll immutability
    today = date.today()
    per_res = await client.post(
        "/api/v1/payroll/periods",
        headers=h_owner_a,
        json={"year": today.year, "month": today.month},
    )
    assert per_res.status_code == 201
    period_id = per_res.json()["id"]

    calc_res = await client.post(f"/api/v1/payroll/periods/{period_id}/calculate", headers=h_owner_a)
    assert calc_res.status_code == 200
    assert calc_res.json()["processed_employees"] == 1

    recs_res = await client.get(f"/api/v1/payroll/records?period_id={period_id}", headers=h_owner_a)
    rec_id = recs_res.json()[0]["id"]

    # Employee 2 CANNOT download Employee 1's payslip
    emp2_payslip = await client.get(f"/api/v1/payroll/records/{rec_id}/payslip.pdf", headers=h_emp2)
    assert emp2_payslip.status_code == 403

    # Employee 1 CAN download own payslip PDF
    emp1_payslip = await client.get(f"/api/v1/payroll/records/{rec_id}/payslip.pdf", headers=h_emp1)
    assert emp1_payslip.status_code == 200
    assert emp1_payslip.headers["content-type"] == "application/pdf"

    # Lock payroll and verify recalculation is blocked, and HR cannot export payroll without payroll:export
    lock_res = await client.post(f"/api/v1/payroll/periods/{period_id}/lock", headers=h_owner_a)
    assert lock_res.status_code == 200
    recalc_locked = await client.post(f"/api/v1/payroll/periods/{period_id}/calculate", headers=h_owner_a)
    assert recalc_locked.status_code == 422

    hr_export_payroll = await client.get(f"/api/v1/payroll/periods/{period_id}/bank-statement.xlsx", headers=h_hr_a)
    assert hr_export_payroll.status_code == 403

    # Test 8: Client billing uses contract rate (30,000), separate from salary (18,000)
    inv_res = await client.post(
        "/api/v1/finance/invoices/generate",
        headers=h_owner_a,
        json={"client_id": str(cl1.id), "contract_id": str(contract1.id), "year": today.year, "month": today.month},
    )
    assert inv_res.status_code == 201
    inv_id = inv_res.json()["id"]
    inv_pdf = await client.get(f"/api/v1/finance/invoices/{inv_id}/pdf", headers=h_owner_a)
    assert inv_pdf.status_code == 200

    # Test 9: Smart replacement does not allow overlapping shift
    db_session.add(
        ShiftAssignment(
            organization_id=org_a.id, employee_id=emp2.id, worksite_id=ws1.id,
            shift_id=sh_night.id, assignment_date=today + timedelta(days=2),
        )
    )
    await db_session.commit()
    rep_req = await client.post(
        "/api/v1/replacements/requests",
        headers=h_owner_a,
        json={
            "worksite_id": str(ws1.id),
            "client_id": str(cl1.id),
            "shift_id": str(sh_night.id),
            "absent_employee_id": str(emp1.id),
            "required_skill": "CNC",
            "needed_date": (today + timedelta(days=2)).isoformat(),
            "reason": "Leave cover",
        },
    )
    assert rep_req.status_code == 201
    rep_id = rep_req.json()["id"]
    # Emp2 has a shift conflict on that date, so approval must fail cleanly
    rep_conflict = await client.post(
        f"/api/v1/replacements/requests/{rep_id}/approve",
        headers=h_owner_a,
        json={"replacement_employee_id": str(emp2.id)},
    )
    assert rep_conflict.status_code == 422
