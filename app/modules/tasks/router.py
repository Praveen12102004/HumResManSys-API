from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import NotFoundError
from app.core.permissions import CurrentUser
from app.modules.tasks.models import IncidentReport, Task

router = APIRouter(prefix="/tasks", tags=["Tasks & Site Operations"])


class TaskCreate(BaseModel):
    worksite_id: UUID
    assigned_employee_id: UUID | None = None
    title: str
    instructions: str | None = None
    priority: str = "medium"
    due_at: datetime | None = None


class TaskResponse(TaskCreate):
    id: UUID
    status: str
    completed_at: datetime | None = None


class IncidentCreate(BaseModel):
    worksite_id: UUID
    employee_id: UUID | None = None
    category: str
    severity: str = "medium"
    description: str


class IncidentResponse(IncidentCreate):
    id: UUID
    status: str


@router.get("", response_model=list[TaskResponse])
async def list_tasks(
    worksite_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("tasks:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(Task).where(Task.organization_id == current_user.organization_id)
    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(Task.assigned_employee_id == current_user.employee_id)
    if worksite_id:
        q = q.where(Task.worksite_id == worksite_id)
    rows = (await db.execute(q.order_by(Task.created_at.desc()))).scalars().all()
    return [
        TaskResponse(
            id=t.id,
            worksite_id=t.worksite_id,
            assigned_employee_id=t.assigned_employee_id,
            title=t.title,
            instructions=t.instructions,
            priority=t.priority,
            due_at=t.due_at,
            status=t.status,
            completed_at=t.completed_at,
        )
        for t in rows
    ]


@router.post("", response_model=TaskResponse, status_code=201)
async def create_task(
    payload: TaskCreate,
    current_user: CurrentUser = Depends(require_permissions("tasks:create")),
    db: AsyncSession = Depends(get_db),
):
    t = Task(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(t)
    await db.flush()
    return TaskResponse(id=t.id, **payload.model_dump(), status=t.status, completed_at=None)


@router.patch("/{task_id}/status", response_model=TaskResponse)
async def update_task_status(
    task_id: UUID,
    status: str,
    current_user: CurrentUser = Depends(require_permissions("tasks:view")),
    db: AsyncSession = Depends(get_db),
):
    t = (
        await db.execute(
            select(Task).where(Task.id == task_id, Task.organization_id == current_user.organization_id)
        )
    ).scalar_one_or_none()
    if not t:
        raise NotFoundError("Task not found")
    t.status = status
    if status == "completed":
        t.completed_at = datetime.now(UTC)
    return TaskResponse(
        id=t.id,
        worksite_id=t.worksite_id,
        assigned_employee_id=t.assigned_employee_id,
        title=t.title,
        instructions=t.instructions,
        priority=t.priority,
        due_at=t.due_at,
        status=t.status,
        completed_at=t.completed_at,
    )


@router.get("/incidents", response_model=list[IncidentResponse])
async def list_incidents(
    current_user: CurrentUser = Depends(require_permissions("tasks:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(IncidentReport)
            .where(IncidentReport.organization_id == current_user.organization_id)
            .order_by(IncidentReport.created_at.desc())
        )
    ).scalars().all()
    return [
        IncidentResponse(
            id=i.id,
            worksite_id=i.worksite_id,
            employee_id=i.employee_id,
            category=i.category,
            severity=i.severity,
            description=i.description,
            status=i.status,
        )
        for i in rows
    ]


@router.post("/incidents", response_model=IncidentResponse, status_code=201)
async def create_incident(
    payload: IncidentCreate,
    current_user: CurrentUser = Depends(require_permissions("tasks:view")),
    db: AsyncSession = Depends(get_db),
):
    inc = IncidentReport(organization_id=current_user.organization_id, **payload.model_dump())
    db.add(inc)
    await db.flush()
    return IncidentResponse(id=inc.id, **payload.model_dump(), status=inc.status)
