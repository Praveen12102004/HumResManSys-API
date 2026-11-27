from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_permissions
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.permissions import CurrentUser
from app.integrations.storage import get_storage_provider
from app.modules.finance.models import DocumentRecord
from app.shared.audit import record_audit_log

router = APIRouter(prefix="/documents", tags=["Secure Document Vault"])

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "text/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB


@router.get("", response_model=list[dict])
async def list_documents(
    entity_type: str | None = None,
    entity_id: UUID | None = None,
    current_user: CurrentUser = Depends(require_permissions("documents:view")),
    db: AsyncSession = Depends(get_db),
):
    q = select(DocumentRecord).where(DocumentRecord.organization_id == current_user.organization_id)
    if current_user.is_employee_only() and current_user.employee_id:
        q = q.where(DocumentRecord.entity_type == "employee", DocumentRecord.entity_id == current_user.employee_id)
    else:
        if entity_type:
            q = q.where(DocumentRecord.entity_type == entity_type)
        if entity_id:
            q = q.where(DocumentRecord.entity_id == entity_id)

    rows = (await db.execute(q.order_by(DocumentRecord.created_at.desc()))).scalars().all()
    storage = get_storage_provider()
    return [
        {
            "id": str(d.id),
            "entity_type": d.entity_type,
            "entity_id": str(d.entity_id),
            "title": d.title,
            "category": d.category,
            "mime_type": d.mime_type,
            "file_size_bytes": d.file_size_bytes,
            "version": d.version,
            "expiry_date": d.expiry_date.isoformat() if d.expiry_date else None,
            "verification_status": d.verification_status,
            "download_token": storage.generate_signed_token(d.object_key, str(current_user.organization_id), 600),
        }
        for d in rows
    ]


@router.post("/upload", status_code=201)
async def upload_document(
    entity_type: str = Form(...),
    entity_id: UUID = Form(...),
    title: str = Form(...),
    category: str = Form(...),
    expiry_date: date | None = Form(None),
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_permissions("documents:upload")),
    db: AsyncSession = Depends(get_db),
):
    if file.content_type not in ALLOWED_MIME_TYPES:
        raise BusinessRuleError(f"Unsupported file type: {file.content_type}")
    content = await file.read()
    if len(content) > MAX_FILE_SIZE_BYTES:
        raise BusinessRuleError("File exceeds 10 MB security limit")

    storage = get_storage_provider()
    object_key = storage.save_bytes(f"{current_user.organization_id}/{entity_type}", file.filename or "doc.bin", content)

    doc = DocumentRecord(
        organization_id=current_user.organization_id,
        entity_type=entity_type,
        entity_id=entity_id,
        title=title,
        category=category,
        object_key=object_key,
        mime_type=file.content_type or "application/octet-stream",
        file_size_bytes=len(content),
        expiry_date=expiry_date,
    )
    db.add(doc)
    await db.flush()
    await record_audit_log(
        db,
        organization_id=current_user.organization_id,
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        action="document.uploaded",
        entity_type="document",
        entity_id=str(doc.id),
        new_value={"title": title, "category": category},
    )
    return {"id": str(doc.id), "title": doc.title}


@router.get("/{document_id}/download")
async def download_document(
    document_id: UUID,
    current_user: CurrentUser = Depends(require_permissions("documents:view")),
    db: AsyncSession = Depends(get_db),
):
    doc = (
        await db.execute(
            select(DocumentRecord).where(
                DocumentRecord.id == document_id,
                DocumentRecord.organization_id == current_user.organization_id,
            )
        )
    ).scalar_one_or_none()
    if not doc:
        raise NotFoundError("Document not found")
    if current_user.is_employee_only() and doc.entity_id != current_user.employee_id:
        raise ForbiddenError("Cannot access another employee's document")

    storage = get_storage_provider()
    data = storage.read_bytes(doc.object_key)
    return Response(
        content=data,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{doc.title}"'},
    )
