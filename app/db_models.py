"""Central model registry for SQLAlchemy metadata & Alembic migrations."""

from app.core.database import Base  # noqa: F401
from app.modules.attendance.models import (  # noqa: F401
    AttendanceCorrection,
    AttendanceEvent,
    AttendanceRecord,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    ReplacementAssignment,
    ReplacementRequest,
)
from app.modules.clients.models import (  # noqa: F401
    Client,
    ClientCommunication,
    ClientContact,
    ClientContract,
    ContractRate,
)
from app.modules.deployment.models import (  # noqa: F401
    Deployment,
    Holiday,
    ManpowerRequirement,
    Shift,
    ShiftAssignment,
    ShiftSwapRequest,
)
from app.modules.employees.models import (  # noqa: F401
    Applicant,
    Employee,
    EmployeeBankDetail,
    EmployeeDocument,
    EmployeeSkill,
    EmploymentHistory,
)
from app.modules.finance.models import (  # noqa: F401
    ApprovalRequest,
    DocumentRecord,
    Expense,
    Invoice,
    InvoiceItem,
    LoanAdvance,
    Notification,
    Payment,
)
from app.modules.organizations.models import BusinessRule, Organization, OrganizationSetting  # noqa: F401
from app.modules.payroll.models import (  # noqa: F401
    ESIRecord,
    PayrollItem,
    PayrollPeriod,
    PayrollRecord,
    Payslip,
    PFRecord,
    SalaryStructure,
    StatutoryConfiguration,
)
from app.modules.projects.models import Project  # noqa: F401
from app.modules.tasks.models import IncidentReport, Task  # noqa: F401
from app.modules.users.models import AuditLog, RefreshToken, Role, User, UserRole  # noqa: F401
from app.modules.worksites.models import Department, Geofence, Worksite  # noqa: F401
