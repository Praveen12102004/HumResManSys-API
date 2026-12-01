from datetime import date, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import ROLE_PERMISSION_MAP
from app.core.security import hash_password
from app.modules.clients.models import Client
from app.modules.employees.models import Employee
from app.modules.organizations.models import Organization
from app.modules.users.models import Role, User, UserRole
from app.modules.worksites.models import Worksite


@pytest.mark.asyncio
async def test_12_module_proposal_connected_workflow(
    client: AsyncClient, db_session: AsyncSession
):
    org = Organization(name="TamilNex Demo", slug="tamilnex-demo")
    db_session.add(org)
    await db_session.flush()

    roles = {}
    for code, perms in ROLE_PERMISSION_MAP.items():
        r = Role(organization_id=org.id, code=code, name=code.replace("_", " ").title(), permissions_json=perms)
        db_session.add(r)
        roles[code] = r
    await db_session.flush()

    pm_user = User(
        organization_id=org.id,
        email="pm@tamilnex.in",
        full_name="Project Manager",
        password_hash=hash_password("PmPass@123"),
    )
    db_session.add(pm_user)
    await db_session.flush()
    db_session.add(UserRole(user_id=pm_user.id, role_id=roles["project_manager"].id))

    cl = Client(organization_id=org.id, code="CL-TN", legal_name="Titan Industries Ltd", trade_name="Titan Ind")
    db_session.add(cl)
    await db_session.flush()

    ws = Worksite(
        organization_id=org.id,
        client_id=cl.id,
        site_code="WS-TN-1",
        name="Hosur Assembly",
        address="Hosur",
        latitude=12.7409,
        longitude=77.8253,
        geofence_radius_meters=200,
        required_headcount=4,
        qr_secret_token="QRTN1",
    )
    db_session.add(ws)
    await db_session.flush()

    emp_a = Employee(
        organization_id=org.id,
        employee_code="TN-01",
        full_name="Karthik Raja",
        mobile="9888800001",
        joining_date=date(2026, 1, 1),
        designation="Fitter",
        skill_category="Mechanical Fitter",
        experience_years=Decimal("3.0"),
        status="available",
    )
    db_session.add(emp_a)
    await db_session.commit()

    login_res = await client.post("/api/v1/auth/login", json={"email": "pm@tamilnex.in", "password": "PmPass@123"})
    assert login_res.status_code == 200
    h = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

    # 1. Client Contacts & Communications (Module 03)
    ct = await client.post(
        "/api/v1/clients/contacts",
        headers=h,
        json={"client_id": str(cl.id), "full_name": "Suresh HR", "role_type": "hr", "phone": "9900112233"},
    )
    assert ct.status_code == 201
    comm = await client.post(
        "/api/v1/clients/communications",
        headers=h,
        json={
            "client_id": str(cl.id),
            "comm_type": "clarification",
            "subject": "Shift & Safety Clarification",
            "summary": "Confirmed 8-hour shift and safety shoe policy.",
        },
    )
    assert comm.status_code == 201

    # 2. Manpower Requirement & Feasibility Check (Module 04)
    req_res = await client.post(
        "/api/v1/deployment/requirements",
        headers=h,
        json={
            "client_id": str(cl.id),
            "worksite_id": str(ws.id),
            "role_title": "Mechanical Fitter",
            "skill_category": "Mechanical Fitter",
            "required_count": 2,
            "urgency": "high",
            "experience_required_years": 2.0,
            "start_date": date.today().isoformat(),
        },
    )
    assert req_res.status_code == 201
    req_id = req_res.json()["id"]

    feas = await client.get(f"/api/v1/deployment/requirements/{req_id}/feasibility", headers=h)
    assert feas.status_code == 200
    assert feas.json()["immediately_available_count"] == 1
    assert feas.json()["recruitment_shortage"] == 1

    # 3. Create Project linked to Client & Requirement (Module 05)
    proj_res = await client.post(
        "/api/v1/projects",
        headers=h,
        json={
            "name": "Hosur Line 4 Setup",
            "client_id": str(cl.id),
            "requirement_id": req_id,
            "worksite_id": str(ws.id),
            "required_headcount": 2,
            "start_date": date.today().isoformat(),
        },
    )
    assert proj_res.status_code == 201
    proj_id = proj_res.json()["id"]

    # 4. Shift & Holiday Calendar (Module 07)
    sh_res = await client.post(
        "/api/v1/deployment/shifts",
        headers=h,
        json={
            "worksite_id": str(ws.id),
            "project_id": proj_id,
            "name": "Hosur Day Shift",
            "start_time": "08:00:00",
            "end_time": "17:00:00",
            "weekly_off_days": ["Sunday"],
        },
    )
    assert sh_res.status_code == 201
    shift_id = sh_res.json()["id"]

    hol_res = await client.post(
        "/api/v1/deployment/holidays",
        headers=h,
        json={"project_id": proj_id, "holiday_date": "2026-01-15", "name": "Pongal"},
    )
    assert hol_res.status_code == 201

    # 5. Allocation & Double-Allocation Prevention (Module 06)
    dep_res = await client.post(
        "/api/v1/deployment",
        headers=h,
        json={
            "employee_id": str(emp_a.id),
            "client_id": str(cl.id),
            "worksite_id": str(ws.id),
            "project_id": proj_id,
            "shift_id": shift_id,
            "requirement_id": req_id,
            "role_title": "Mechanical Fitter",
            "start_date": date.today().isoformat(),
            "planned_release_date": (date.today() + timedelta(days=7)).isoformat(),
        },
    )
    assert dep_res.status_code == 201
    dep_id = dep_res.json()["id"]

    double_alloc = await client.post(
        "/api/v1/deployment",
        headers=h,
        json={
            "employee_id": str(emp_a.id),
            "client_id": str(cl.id),
            "worksite_id": str(ws.id),
            "project_id": proj_id,
            "role_title": "Mechanical Fitter",
            "start_date": date.today().isoformat(),
        },
    )
    assert double_alloc.status_code == 422

    # 6. Project Monitoring & Dashboard KPIs (Module 01 & 11)
    mon = await client.get("/api/v1/deployment/project-monitoring", headers=h)
    assert mon.status_code == 200
    assert mon.json()[0]["deployed"] == 1
    assert mon.json()[0]["vacant"] == 1
    assert mon.json()[0]["upcoming_releases_14d"] == 1

    dash = await client.get("/api/v1/analytics/dashboard", headers=h)
    assert dash.status_code == 200
    assert dash.json()["kpis"]["active_projects"] == 1

    # 7. Release from Project returns employee to available pool (Module 06)
    rel = await client.post(
        f"/api/v1/deployment/{dep_id}/release",
        headers=h,
        json={"release_date": date.today().isoformat(), "reason": "Phase 1 complete"},
    )
    assert rel.status_code == 200
    assert rel.json()["employee_status"] == "available"

    # 8. Reports export for new Proposal report types (Module 12)
    rep = await client.get("/api/v1/reports/export/projects?fmt=csv", headers=h)
    assert rep.status_code == 200
    assert "Hosur Line 4 Setup" in rep.text
