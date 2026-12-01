from uuid import UUID

import jwt
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.security import decode_access_token
from app.modules.analytics.router import router as analytics_router
from app.modules.attendance.router import router as attendance_router
from app.modules.authentication.router import router as auth_router
from app.modules.clients.router import router as clients_router
from app.modules.deployment.router import router as deployment_router
from app.modules.documents.router import router as documents_router
from app.modules.employees.router import router as employees_router
from app.modules.finance.router import router as finance_router
from app.modules.leave.router import router as leave_router
from app.modules.notifications.router import router as notifications_router
from app.modules.organizations.router import router as org_router
from app.modules.payroll.router import router as payroll_router
from app.modules.projects.router import router as projects_router
from app.modules.recruitment.router import router as recruitment_router
from app.modules.replacements.router import router as replacements_router
from app.modules.reports.router import router as reports_router
from app.modules.tasks.router import router as tasks_router
from app.modules.users.router import router as admin_router
from app.modules.worksites.router import router as worksites_router
from app.shared.ws_manager import ws_manager

settings = get_settings()
configure_logging()


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

api_prefix = settings.API_V1_PREFIX
for router in [
    auth_router,
    org_router,
    admin_router,
    clients_router,
    projects_router,
    worksites_router,
    employees_router,
    recruitment_router,
    deployment_router,
    attendance_router,
    leave_router,
    replacements_router,
    tasks_router,
    payroll_router,
    finance_router,
    analytics_router,
    reports_router,
    documents_router,
    notifications_router,
]:
    app.include_router(router, prefix=api_prefix)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": settings.APP_NAME, "environment": settings.APP_ENV}


@app.websocket(f"{api_prefix}/ws")
async def websocket_endpoint(websocket: WebSocket, token: str):
    try:
        payload = decode_access_token(token)
        org_id = UUID(payload["org"])
    except (jwt.PyJWTError, ValueError, KeyError):
        await websocket.close(code=4001)
        return

    await ws_manager.connect(org_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(org_id, websocket)
