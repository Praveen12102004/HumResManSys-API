from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.permissions import CurrentUser
from app.modules.finance.models import Notification
from app.shared.schemas import MessageResponse

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[dict])
async def list_notifications(
    current_user: CurrentUser = Depends(require_permissions("notifications:view")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Notification)
            .where(
                Notification.organization_id == current_user.organization_id,
                Notification.user_id == current_user.id,
            )
            .order_by(Notification.created_at.desc())
            .limit(40)
        )
    ).scalars().all()
    return [
        {
            "id": str(n.id),
            "title": n.title,
            "message": n.message,
            "category": n.category,
            "action_url": n.action_url,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat(),
        }
        for n in rows
    ]


@router.post("/{notification_id}/read", response_model=MessageResponse)
async def mark_notification_read(
    notification_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("notifications:view")),
    db: AsyncSession = Depends(get_db),
):
    n = (
        await db.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == current_user.id,
                Notification.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if n:
        n.is_read = True
    return MessageResponse(message="Marked as read")
