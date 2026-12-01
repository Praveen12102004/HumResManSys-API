import asyncio
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.permissions import ROLE_PERMISSION_MAP
from app.core.security import encrypt_sensitive, hash_password
from app.modules.attendance.models import (
    AttendanceRecord,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    ReplacementRequest,
)
from app.modules.clients.models import (
    Client,
    ClientCommunication,
    ClientContact,
    ClientContract,
    ContractRate,
)
from app.modules.deployment.models import Deployment, Holiday, ManpowerRequirement, Shift
from app.modules.employees.models import Applicant, Employee, EmployeeBankDetail, EmployeeSkill
from app.modules.finance.models import Expense, Invoice, InvoiceItem, LoanAdvance, Notification
from app.modules.organizations.models import BusinessRule, Organization
from app.modules.payroll.models import PayrollPeriod, SalaryStructure, StatutoryConfiguration
from app.modules.payroll.service import run_payroll_calculation
from app.modules.projects.models import Project
from app.modules.tasks.models import IncidentReport, Task
from app.modules.users.models import Role, User, UserRole
from app.modules.worksites.models import Geofence, Worksite


async def ensure_proposal_entities(db, org_id) -> None:
    """Idempotently seed PM/CM roles, Projects, Client Contacts/Comms, and Holidays on existing DBs."""
    for code in ("project_manager", "client_manager"):
        existing_role = (
            await db.execute(select(Role).where(Role.organization_id == org_id, Role.code == code))
        ).scalar_one_or_none()
        if not existing_role:
            db.add(
                Role(
                    organization_id=org_id,
                    code=code,
                    name=code.replace("_", " ").title(),
                    permissions_json=ROLE_PERMISSION_MAP[code],
                )
            )
    await db.flush()

    existing_projects = (
        await db.execute(select(Project).where(Project.organization_id == org_id))
    ).scalars().all()
    if existing_projects:
        return

    clients = (await db.execute(select(Client).where(Client.organization_id == org_id))).scalars().all()
    sites = (await db.execute(select(Worksite).where(Worksite.organization_id == org_id))).scalars().all()
    reqs = (await db.execute(select(ManpowerRequirement).where(ManpowerRequirement.organization_id == org_id))).scalars().all()
    deps = (await db.execute(select(Deployment).where(Deployment.organization_id == org_id, Deployment.status == "active"))).scalars().all()
    today = date.today()

    for idx, cl in enumerate(clients):
        ws = next((s for s in sites if s.client_id == cl.id), None)
        req = next((r for r in reqs if r.client_id == cl.id), None)
        proj = Project(
            organization_id=org_id,
            project_code=f"PRJ-{101 + idx}",
            name=f"{cl.trade_name} — {ws.name if ws else 'Core Staffing'}",
            client_id=cl.id,
            requirement_id=req.id if req else None,
            worksite_id=ws.id if ws else None,
            scope_summary="End-to-end site manpower deployment, shift supervision & daily attendance control.",
            start_date=today - timedelta(days=90),
            expected_end_date=today + timedelta(days=275),
            required_headcount=ws.required_headcount if ws else 5,
            site_contact_name=cl.contact_name,
            site_contact_phone=cl.contact_phone,
            status="active",
        )
        db.add(proj)
        await db.flush()
        for d in deps:
            if d.client_id == cl.id and d.project_id is None:
                d.project_id = proj.id
                if d.planned_release_date is None:
                    d.planned_release_date = today + timedelta(days=10 if idx == 0 else 45)

        db.add(
            ClientContact(
                organization_id=org_id,
                client_id=cl.id,
                full_name=cl.contact_name or "Operations Lead",
                role_type="decision_maker",
                designation="Plant / Operations Head",
                email=cl.contact_email,
                phone=cl.contact_phone,
                is_primary=True,
            )
        )
        db.add(
            ClientCommunication(
                organization_id=org_id,
                client_id=cl.id,
                project_id=proj.id,
                comm_type="confirmation",
                subject="Manpower Deployment & Shift Schedule Confirmed",
                summary="Confirmed day/night shift roster, safety gear checklist, and daily attendance cut-off.",
                follow_up_date=today + timedelta(days=7),
                status="open",
            )
        )

    db.add(
        Holiday(
            organization_id=org_id,
            holiday_date=date(today.year, 1, 26),
            name="Republic Day",
            is_optional=False,
        )
    )
    await db.flush()


async def seed_database() -> None:
    async with AsyncSessionLocal() as db:
        existing_org = (
            await db.execute(select(Organization).where(Organization.slug == "prav-workforce"))
        ).scalar_one_or_none()
        if existing_org:
            await ensure_proposal_entities(db, existing_org.id)
            await db.commit()
            print("Database already seeded (proposal modules synchronized).")
            return

        org = Organization(
            name="Prav Enterprise Workforce Solutions",
            slug="prav-workforce",
            legal_name="Prav Enterprise Workforce Solutions Pvt. Ltd.",
            gstin="27AABCP1234M1Z5",
            pan="AABCP1234M",
            email="admin@pravworkforce.in",
            phone="+91-22-4001-8800",
            address="Level 14, One BKC, Bandra Kurla Complex, Mumbai 400051",
        )
        db.add(org)
        await db.flush()

        # Seed all 16 RBAC roles
        role_map: dict[str, Role] = {}
        for code, perms in ROLE_PERMISSION_MAP.items():
            role = Role(
                organization_id=org.id,
                code=code,
                name=code.replace("_", " ").title(),
                permissions_json=perms,
            )
            db.add(role)
            role_map[code] = role
        await db.flush()

        # Effective-dated Indian Statutory Configuration
        db.add(
            StatutoryConfiguration(
                organization_id=org.id,
                state_code="MH",
                effective_from=date(2025, 4, 1),
                pf_employee_rate_pct=Decimal("12.00"),
                pf_employer_epf_rate_pct=Decimal("3.67"),
                pf_employer_eps_rate_pct=Decimal("8.33"),
                pf_wage_ceiling=Decimal("15000.00"),
                esi_employee_rate_pct=Decimal("0.75"),
                esi_employer_rate_pct=Decimal("3.25"),
                esi_wage_ceiling=Decimal("21000.00"),
                pt_monthly_amount=Decimal("200.00"),
                pt_gross_threshold=Decimal("15000.00"),
            )
        )

        db.add(
            BusinessRule(
                organization_id=org.id,
                rule_code="ATTENDANCE_GRACE_POLICY",
                name="Standard 15-Min Shift Grace Policy",
                effective_from=date(2025, 4, 1),
                config_json={"grace_minutes": 15, "half_day_threshold_minutes": 240, "ot_min_minutes": 15},
            )
        )

        # Clients & Contracts
        c_apex = Client(
            organization_id=org.id,
            code="CL-APEX",
            legal_name="Apex Precision Manufacturing Ltd.",
            trade_name="Apex Manufacturing",
            industry="Automotive & Manufacturing",
            gstin="27AAACA8821B1Z2",
            contact_name="Rajesh Kulkarni",
            contact_email="rajesh.k@apexmfg.in",
            contact_phone="+91-98201-11223",
            credit_period_days=30,
        )
        c_nova = Client(
            organization_id=org.id,
            code="CL-NOVA",
            legal_name="Nova Logistics & Warehousing Pvt. Ltd.",
            trade_name="Nova Logistics",
            industry="Supply Chain & Warehousing",
            gstin="29AAACN4412K1Z8",
            contact_name="Meera Nair",
            contact_email="meera@novalogistics.in",
            contact_phone="+91-98450-44556",
            credit_period_days=45,
        )
        db.add_all([c_apex, c_nova])
        await db.flush()

        today = date.today()
        con_apex = ClientContract(
            organization_id=org.id,
            client_id=c_apex.id,
            contract_number="MSA-APEX-2026-01",
            title="Chakan Plant Technical & Assembly Staffing",
            start_date=today - timedelta(days=180),
            end_date=today + timedelta(days=30),  # Triggers renewal alert!
            service_charge_pct=Decimal("12.00"),
            gst_rate_pct=Decimal("18.00"),
        )
        con_nova = ClientContract(
            organization_id=org.id,
            client_id=c_nova.id,
            contract_number="MSA-NOVA-2026-04",
            title="Bhiwandi Fulfillment Center Operations",
            start_date=today - timedelta(days=90),
            end_date=today + timedelta(days=270),
            service_charge_pct=Decimal("10.00"),
            gst_rate_pct=Decimal("18.00"),
        )
        db.add_all([con_apex, con_nova])
        await db.flush()

        # Worksites with GPS coordinates
        ws_chakan = Worksite(
            organization_id=org.id,
            client_id=c_apex.id,
            site_code="WS-CHK-01",
            name="Apex Chakan Plant II",
            address="MIDC Phase II, Chakan, Pune, Maharashtra",
            city="Pune",
            state="Maharashtra",
            latitude=18.7606,
            longitude=73.8636,
            geofence_radius_meters=250,
            required_headcount=6,
            qr_secret_token="SITEQR-APEXCHK01",
            emergency_contact="+91-20-6677-1100",
        )
        ws_bhiwandi = Worksite(
            organization_id=org.id,
            client_id=c_nova.id,
            site_code="WS-BHW-02",
            name="Nova Hub Bhiwandi",
            address="NH-3 Logistics Park, Bhiwandi, Thane, Maharashtra",
            city="Thane",
            state="Maharashtra",
            latitude=19.2813,
            longitude=73.0483,
            geofence_radius_meters=300,
            required_headcount=4,
            qr_secret_token="SITEQR-NOVABHW02",
            emergency_contact="+91-22-6688-2200",
        )
        db.add_all([ws_chakan, ws_bhiwandi])
        await db.flush()

        for ws in (ws_chakan, ws_bhiwandi):
            db.add(
                Geofence(
                    organization_id=org.id,
                    worksite_id=ws.id,
                    name=f"{ws.name} Main Gate",
                    latitude=ws.latitude,
                    longitude=ws.longitude,
                    radius_meters=ws.geofence_radius_meters,
                )
            )

        # Contract billing rates (separate from salary!)
        db.add_all([
            ContractRate(
                organization_id=org.id, contract_id=con_apex.id, worksite_id=ws_chakan.id,
                skill_category="Machine Operator", billing_unit="monthly",
                base_rate=Decimal("26500.00"), overtime_rate=Decimal("180.00"),
            ),
            ContractRate(
                organization_id=org.id, contract_id=con_apex.id, worksite_id=ws_chakan.id,
                skill_category="Quality Inspector", billing_unit="monthly",
                base_rate=Decimal("31000.00"), overtime_rate=Decimal("220.00"),
            ),
            ContractRate(
                organization_id=org.id, contract_id=con_nova.id, worksite_id=ws_bhiwandi.id,
                skill_category="Warehouse Associate", billing_unit="monthly",
                base_rate=Decimal("22000.00"), overtime_rate=Decimal("150.00"),
            ),
        ])

        # Shifts (including Cross-Midnight Night Shift)
        sh_day = Shift(
            organization_id=org.id, worksite_id=ws_chakan.id,
            name="Morning General (08:00 - 17:00)", shift_type="day",
            start_time=time(8, 0), end_time=time(17, 0), crosses_midnight=False,
        )
        sh_night = Shift(
            organization_id=org.id, worksite_id=ws_chakan.id,
            name="Night Shift (22:00 - 06:00)", shift_type="night",
            start_time=time(22, 0), end_time=time(6, 0), crosses_midnight=True,
        )
        db.add_all([sh_day, sh_night])
        await db.flush()

        # Employees
        employees_seed = [
            ("EMP-1001", "Arjun Deshmukh", "+91-9811100001", "Machine Operator", "Machine Operator", c_apex.id, ws_chakan.id, "assigned", Decimal("14500"), Decimal("4000"), "101234567801", "3100112201"),
            ("EMP-1002", "Priya Sharma", "+91-9811100002", "Quality Inspector", "Quality Inspector", c_apex.id, ws_chakan.id, "assigned", Decimal("18000"), Decimal("5500"), "101234567802", None),
            ("EMP-1003", "Vikram Patil", "+91-9811100003", "Machine Operator", "Machine Operator", c_apex.id, ws_chakan.id, "assigned", Decimal("14000"), Decimal("3500"), "101234567803", "3100112203"),
            ("EMP-1004", "Suresh Yadav", "+91-9811100004", "Warehouse Associate", "Warehouse Associate", c_nova.id, ws_bhiwandi.id, "assigned", Decimal("12500"), Decimal("3200"), "101234567804", "3100112204"),
            ("EMP-1005", "Karan Verma", "+91-9811100005", "Machine Operator", "Machine Operator", None, None, "available", Decimal("14000"), Decimal("3000"), "101234567805", "3100112205"),
            ("EMP-1006", "Anita Joshi", "+91-9811100006", "Warehouse Associate", "Warehouse Associate", None, None, "available", Decimal("13000"), Decimal("3000"), None, "3100112206"),
        ]
        emp_objs: list[Employee] = []
        for code, name, mob, desig, skill, cl_id, ws_id, st, basic, hra, uan, esic in employees_seed:
            e = Employee(
                organization_id=org.id,
                employee_code=code,
                full_name=name,
                mobile=mob,
                email=f"{code.lower()}@pravworkforce.in",
                joining_date=today - timedelta(days=200),
                designation=desig,
                skill_category=skill,
                experience_years=Decimal("3.5"),
                aadhaar_encrypted=encrypt_sensitive("456789012345"),
                aadhaar_last4="2345",
                uan_number=uan,
                esic_ip_number=esic,
                kyc_verified=True,
                current_client_id=cl_id,
                current_worksite_id=ws_id,
                status=st,
            )
            db.add(e)
            await db.flush()
            db.add(EmployeeSkill(organization_id=org.id, employee_id=e.id, skill_name=skill, proficiency_level=4, certified=True))
            db.add(
                EmployeeBankDetail(
                    organization_id=org.id, employee_id=e.id, bank_name="State Bank of India",
                    ifsc_code="SBIN0001234", account_number_encrypted=encrypt_sensitive("998877665544") or "",
                    account_last4="5544",
                )
            )
            db.add(
                SalaryStructure(
                    organization_id=org.id, employee_id=e.id, wage_type="monthly",
                    basic_pay=basic, hra_amount=hra, conveyance_amount=Decimal("1600.00"),
                    special_allowance=Decimal("1500.00"), overtime_hourly_rate=Decimal("140.00"),
                    effective_from=date(2025, 4, 1),
                )
            )
            if ws_id and cl_id:
                db.add(
                    Deployment(
                        organization_id=org.id, employee_id=e.id, client_id=cl_id,
                        worksite_id=ws_id, shift_id=sh_day.id, role_title=desig,
                        start_date=today - timedelta(days=120), status="active",
                    )
                )
            emp_objs.append(e)

        # Users across all 3 portals
        users_seed = [
            ("praveen@pravworkforce.in", "Praveen", "agency_owner", None, None, "Praveen&2004"),
            ("owner@pravworkforce.in", "Pravin Deshpande (Agency Owner)", "agency_owner", None, None, "PravErp@2026"),
            ("hr@pravworkforce.in", "Sneha Kulkarni (HR Manager)", "hr_manager", None, None, "PravErp@2026"),
            ("ops@pravworkforce.in", "Rohan Mehta (Operations Manager)", "operations_manager", None, None, "PravErp@2026"),
            ("payroll@pravworkforce.in", "Deepak Nair (Payroll Manager)", "payroll_manager", None, None, "PravErp@2026"),
            ("client@apexmfg.in", "Rajesh Kulkarni (Apex Client Admin)", "client_admin", c_apex.id, None, "PravErp@2026"),
            ("arjun@pravworkforce.in", "Arjun Deshmukh (Worker)", "employee", None, emp_objs[0].id, "PravErp@2026"),
        ]
        admin_user_id = None
        for email, fname, role_code, cl_id, emp_id, pwd in users_seed:
            u = User(
                organization_id=org.id,
                email=email,
                full_name=fname,
                password_hash=hash_password(pwd),
                client_id=cl_id,
                employee_id=emp_id,
            )
            db.add(u)
            await db.flush()
            db.add(UserRole(user_id=u.id, role_id=role_map[role_code].id))
            if role_code == "agency_owner":
                admin_user_id = u.id

        # Manpower Requirements
        db.add(
            ManpowerRequirement(
                organization_id=org.id, client_id=c_apex.id, worksite_id=ws_chakan.id,
                shift_id=sh_day.id, role_title="Machine Operator", skill_category="Machine Operator",
                required_count=6, budget_per_head=Decimal("22000.00"), start_date=today - timedelta(days=60),
            )
        )

        # Leave Types, Balances & Sample Pending Request
        lt_cl = LeaveType(organization_id=org.id, code="CL", name="Casual Leave", is_paid=True, annual_quota=Decimal("12.0"))
        lt_sl = LeaveType(organization_id=org.id, code="SL", name="Sick Leave", is_paid=True, annual_quota=Decimal("8.0"))
        db.add_all([lt_cl, lt_sl])
        await db.flush()

        for e in emp_objs:
            db.add(LeaveBalance(organization_id=org.id, employee_id=e.id, leave_type_id=lt_cl.id, year=today.year, allocated_days=Decimal("12.0"), used_days=Decimal("2.0")))
            db.add(LeaveBalance(organization_id=org.id, employee_id=e.id, leave_type_id=lt_sl.id, year=today.year, allocated_days=Decimal("8.0"), used_days=Decimal("1.0")))

        db.add(
            LeaveRequest(
                organization_id=org.id, employee_id=emp_objs[2].id, leave_type_id=lt_cl.id,
                start_date=today + timedelta(days=1), end_date=today + timedelta(days=2),
                total_days=Decimal("2.0"), reason="Family function in Satara", status="pending",
            )
        )

        # Open Replacement Request
        db.add(
            ReplacementRequest(
                organization_id=org.id, worksite_id=ws_chakan.id, client_id=c_apex.id,
                shift_id=sh_day.id, absent_employee_id=emp_objs[2].id,
                required_skill="Machine Operator", needed_date=today,
                reason="Shortage due to unscheduled absence on Chakan Line B",
            )
        )

        # Attendance Records over last 5 days + today
        for offset in range(5, -1, -1):
            d = today - timedelta(days=offset)
            for idx, e in enumerate(emp_objs[:4]):
                ci = datetime.combine(d, time(8, 5 if idx != 2 else 28), tzinfo=UTC)
                co = datetime.combine(d, time(17, 30 if idx == 0 else 5), tzinfo=UTC)
                db.add(
                    AttendanceRecord(
                        organization_id=org.id,
                        employee_id=e.id,
                        client_id=e.current_client_id or c_apex.id,
                        worksite_id=e.current_worksite_id or ws_chakan.id,
                        shift_id=sh_day.id,
                        attendance_date=d,
                        check_in_at=ci,
                        check_out_at=co if offset > 0 or idx < 2 else None,
                        check_in_lat=ws_chakan.latitude,
                        check_in_lon=ws_chakan.longitude,
                        distance_from_site_meters=24.5,
                        geofence_verified=True,
                        punch_method="mobile_gps",
                        working_minutes=505 if offset > 0 else 480,
                        overtime_minutes=30 if idx == 0 else 0,
                        late_minutes=28 if idx == 2 else 0,
                        status="late" if idx == 2 else "present",
                        approval_status="client_approved" if offset > 0 else "pending",
                    )
                )

        # Applicants in recruitment pipeline
        db.add_all([
            Applicant(organization_id=org.id, full_name="Nikhil Sawant", mobile="+91-9822200011", applied_role="CNC Operator", skill_category="Machine Operator", experience_years=Decimal("4.0"), stage="interview", verification_status="verified"),
            Applicant(organization_id=org.id, full_name="Pooja More", mobile="+91-9822200012", applied_role="Quality Analyst", skill_category="Quality Inspector", experience_years=Decimal("2.5"), stage="verification", verification_status="pending"),
        ])

        # Tasks & Incidents
        db.add_all([
            Task(organization_id=org.id, worksite_id=ws_chakan.id, assigned_employee_id=emp_objs[0].id, title="CNC Line B Preventive Calibration", instructions="Verify spindle alignment before shift handover.", priority="high", status="in_progress"),
            Task(organization_id=org.id, worksite_id=ws_chakan.id, assigned_employee_id=emp_objs[1].id, title="Batch #402 Quality Sampling", instructions="Log dimensional tolerances for 25 units.", priority="medium", status="completed"),
        ])
        db.add(IncidentReport(organization_id=org.id, worksite_id=ws_chakan.id, category="safety", severity="low", description="Safety goggles restocked at Bay 3."))

        # Loan/Advance, Expense, Invoice & Payroll Run
        db.add(LoanAdvance(organization_id=org.id, employee_id=emp_objs[0].id, request_type="advance", principal_amount=Decimal("6000.00"), monthly_deduction=Decimal("2000.00"), outstanding_balance=Decimal("4000.00"), reason="Medical emergency", status="active"))
        db.add(Expense(organization_id=org.id, client_id=c_apex.id, worksite_id=ws_chakan.id, category="site", description="PPE & Safety Boots Issue", expense_date=today - timedelta(days=5), amount=Decimal("18500.00")))

        inv = Invoice(
            organization_id=org.id, client_id=c_apex.id, contract_id=con_apex.id,
            invoice_number="INV-2026-0098", invoice_type="tax_invoice",
            billing_period_start=today.replace(day=1), billing_period_end=today,
            invoice_date=today - timedelta(days=35), due_date=today - timedelta(days=5),
            subtotal=Decimal("185000.00"), tax_rate_pct=Decimal("18.00"),
            tax_amount=Decimal("33300.00"), total_amount=Decimal("218300.00"),
            paid_amount=Decimal("100000.00"), status="overdue",
        )
        db.add(inv)
        await db.flush()
        db.add(InvoiceItem(organization_id=org.id, invoice_id=inv.id, worksite_id=ws_chakan.id, description="Technical & Operator Staffing (Chakan Plant II)", quantity=Decimal("6.00"), unit_rate=Decimal("30833.33"), amount=Decimal("185000.00")))

        # Run initial Payroll Period calculation for current month
        period = PayrollPeriod(
            organization_id=org.id, year=today.year, month=today.month,
            period_start=today.replace(day=1), period_end=today,
        )
        db.add(period)
        await db.flush()
        await run_payroll_calculation(db, organization_id=org.id, period_id=period.id)

        if admin_user_id:
            db.add(
                Notification(
                    organization_id=org.id,
                    user_id=admin_user_id,
                    title="Contract Renewal Due Soon",
                    message="Apex Manufacturing contract MSA-APEX-2026-01 expires in 30 days.",
                    category="contract",
                    action_url="/clients",
                )
            )

        await ensure_proposal_entities(db, org.id)
        await db.commit()
        print("Database seeded successfully.")


if __name__ == "__main__":
    asyncio.run(seed_database())
