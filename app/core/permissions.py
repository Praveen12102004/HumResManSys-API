from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

# Complete RBAC permission vocabulary
ALL_PERMISSIONS: list[str] = [
    # Dashboard & Analytics
    "dashboard:view",
    "analytics:view",
    "reports:view",
    "reports:export",
    # Clients & Contracts
    "clients:view",
    "clients:create",
    "clients:edit",
    "clients:delete",
    "contracts:view",
    "contracts:create",
    "contracts:edit",
    "contracts:approve",
    # Projects
    "projects:view",
    "projects:create",
    "projects:edit",
    "projects:manage",
    # Worksites
    "worksites:view",
    "worksites:create",
    "worksites:edit",
    "worksites:delete",
    # Employees & Recruitment
    "employees:view",
    "employees:create",
    "employees:edit",
    "employees:delete",
    "employees:view_sensitive",
    "employees:export",
    "recruitment:view",
    "recruitment:manage",
    # Deployment & Shifts
    "deployment:view",
    "deployment:assign",
    "deployment:approve",
    "shifts:view",
    "shifts:manage",
    # Attendance, Leave & Replacements
    "attendance:view",
    "attendance:punch",
    "attendance:edit",
    "attendance:approve",
    "attendance:lock",
    "attendance:override",
    "leave:view",
    "leave:apply",
    "leave:approve",
    "replacements:view",
    "replacements:recommend",
    "replacements:approve",
    # Tasks & Incidents
    "tasks:view",
    "tasks:create",
    "tasks:verify",
    # Payroll & Compliance
    "payroll:view",
    "payroll:process",
    "payroll:approve",
    "payroll:lock",
    "payroll:export",
    "payslips:view_own",
    "payslips:view_all",
    "compliance:view",
    "compliance:manage",
    # Finance, Billing & Loans
    "invoices:view",
    "invoices:create",
    "invoices:approve",
    "payments:record",
    "finance:view",
    "finance:manage",
    "loans:view",
    "loans:apply",
    "loans:approve",
    # Documents, Notifications & Administration
    "documents:view",
    "documents:upload",
    "documents:verify",
    "documents:delete",
    "notifications:view",
    "users:view",
    "users:manage",
    "roles:manage",
    "audit:view",
    "settings:manage",
]

ROLE_PERMISSION_MAP: dict[str, list[str]] = {
    "platform_super_admin": ALL_PERMISSIONS,
    "agency_owner": ALL_PERMISSIONS,
    "agency_admin": [p for p in ALL_PERMISSIONS if p != "roles:manage"] + ["roles:manage"],
    "hr_manager": [
        "dashboard:view", "clients:view", "worksites:view",
        "employees:view", "employees:create", "employees:edit", "employees:view_sensitive", "employees:export",
        "recruitment:view", "recruitment:manage", "deployment:view", "deployment:assign",
        "attendance:view", "leave:view", "leave:approve", "shifts:view",
        "documents:view", "documents:upload", "documents:verify", "reports:view", "reports:export",
        "notifications:view", "tasks:view",
    ],
    "hr_executive": [
        "dashboard:view", "clients:view", "worksites:view",
        "employees:view", "employees:create", "employees:edit",
        "recruitment:view", "recruitment:manage", "leave:view",
        "documents:view", "documents:upload", "notifications:view",
    ],
    "operations_manager": [
        "dashboard:view", "analytics:view", "clients:view", "contracts:view",
        "projects:view", "projects:create", "projects:edit", "projects:manage",
        "worksites:view", "worksites:create", "worksites:edit",
        "employees:view", "deployment:view", "deployment:assign", "deployment:approve",
        "shifts:view", "shifts:manage",
        "attendance:view", "attendance:edit", "attendance:approve",
        "leave:view", "leave:approve",
        "replacements:view", "replacements:recommend", "replacements:approve",
        "tasks:view", "tasks:create", "tasks:verify",
        "reports:view", "reports:export", "notifications:view",
    ],
    "project_manager": [
        "dashboard:view", "analytics:view", "clients:view", "clients:edit", "contracts:view",
        "projects:view", "projects:create", "projects:edit", "projects:manage",
        "worksites:view", "worksites:create", "worksites:edit",
        "employees:view", "deployment:view", "deployment:assign", "deployment:approve",
        "shifts:view", "shifts:manage",
        "attendance:view", "attendance:edit", "attendance:approve",
        "leave:view", "leave:approve",
        "replacements:view", "replacements:recommend", "replacements:approve",
        "tasks:view", "tasks:create", "tasks:verify",
        "documents:view", "reports:view", "reports:export", "notifications:view",
    ],
    "client_manager": [
        "dashboard:view", "analytics:view",
        "clients:view", "clients:create", "clients:edit", "contracts:view",
        "projects:view", "projects:create", "projects:edit",
        "worksites:view", "worksites:create", "worksites:edit",
        "employees:view", "deployment:view", "deployment:assign",
        "shifts:view", "attendance:view", "leave:view",
        "replacements:view", "replacements:recommend",
        "reports:view", "reports:export", "notifications:view",
    ],
    "site_supervisor": [
        "dashboard:view", "worksites:view", "employees:view", "deployment:view",
        "shifts:view", "attendance:view", "attendance:edit", "attendance:approve",
        "leave:view", "leave:approve",
        "replacements:view", "replacements:recommend",
        "tasks:view", "tasks:create", "tasks:verify",
        "notifications:view",
    ],
    "payroll_manager": [
        "dashboard:view", "clients:view", "worksites:view",
        "employees:view", "employees:view_sensitive",
        "attendance:view", "attendance:lock", "leave:view",
        "payroll:view", "payroll:process", "payroll:approve", "payroll:lock", "payroll:export",
        "payslips:view_all", "compliance:view", "compliance:manage",
        "loans:view", "loans:approve", "reports:view", "reports:export", "notifications:view",
    ],
    "finance_manager": [
        "dashboard:view", "analytics:view", "clients:view", "contracts:view",
        "employees:view", "payroll:view",
        "invoices:view", "invoices:create", "invoices:approve", "payments:record",
        "finance:view", "finance:manage", "loans:view", "loans:approve",
        "reports:view", "reports:export", "notifications:view",
    ],
    "compliance_manager": [
        "dashboard:view", "clients:view", "contracts:view", "worksites:view",
        "employees:view", "employees:view_sensitive", "payroll:view",
        "compliance:view", "compliance:manage",
        "documents:view", "documents:verify", "reports:view", "reports:export",
        "audit:view", "notifications:view",
    ],
    "employee": [
        "attendance:punch", "attendance:view", "shifts:view",
        "leave:view", "leave:apply", "tasks:view",
        "payslips:view_own", "loans:view", "loans:apply",
        "documents:view", "documents:upload", "notifications:view",
    ],
    "client_admin": [
        "dashboard:view", "clients:view", "contracts:view", "worksites:view",
        "employees:view", "deployment:view", "attendance:view", "attendance:approve",
        "shifts:view", "replacements:view", "tasks:view",
        "invoices:view", "reports:view", "notifications:view",
    ],
    "client_hr_manager": [
        "dashboard:view", "worksites:view", "employees:view", "deployment:view",
        "attendance:view", "attendance:approve", "shifts:view", "replacements:view", "notifications:view",
    ],
    "client_site_manager": [
        "dashboard:view", "worksites:view", "employees:view", "deployment:view",
        "attendance:view", "attendance:approve", "tasks:view", "notifications:view",
    ],
    "client_attendance_approver": [
        "dashboard:view", "worksites:view", "attendance:view", "attendance:approve", "notifications:view",
    ],
    "client_finance_viewer": [
        "dashboard:view", "contracts:view", "invoices:view", "reports:view", "notifications:view",
    ],
}

CLIENT_ROLES = {
    "client_admin",
    "client_hr_manager",
    "client_site_manager",
    "client_attendance_approver",
    "client_finance_viewer",
}


@dataclass
class CurrentUser:
    id: UUID
    organization_id: UUID
    email: str
    full_name: str
    roles: list[str]
    permissions: set[str]
    client_id: UUID | None = None
    employee_id: UUID | None = None
    portal_type: str = "agency"  # agency | client | employee
    extra: dict[str, Any] = field(default_factory=dict)

    def has_permission(self, permission: str) -> bool:
        if "platform_super_admin" in self.roles or "agency_owner" in self.roles:
            return True
        return permission in self.permissions

    def is_client_user(self) -> bool:
        return self.client_id is not None or any(r in CLIENT_ROLES for r in self.roles)

    def is_employee_only(self) -> bool:
        return self.roles == ["employee"]
