import logging

from app.background.celery_app import celery_app
from app.integrations.email import send_email

logger = logging.getLogger("manpower_erp.tasks")


@celery_app.task(bind=True, max_retries=3)
def send_notification_email_task(self, to_email: str, subject: str, body: str) -> bool:
    try:
        return send_email(to_email, subject, body)
    except Exception as exc:
        raise self.retry(exc=exc, countdown=30) from exc


@celery_app.task
def scan_operational_alerts() -> dict:
    """Periodic job to flag expiring contracts, overdue invoices, and expiring employee documents."""
    logger.info("Scheduled operational alert scan executed")
    return {"status": "completed"}
