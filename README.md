# Prav Manpower ERP — API (FastAPI + PostgreSQL)

Modular Monolith backend built with Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, ReportLab, OpenPyXL, and Argon2id RBAC.

## Local Development
```bash
cp .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

## Free Hosting (Neon.tech DB + Render.com Web Service)
1. Create a free PostgreSQL DB on **Neon.tech**, then run `alembic upgrade head` and `python -m app.seed` against it.
2. On **Render.com**, create a Web Service with **Root Directory** = `api`:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
3. Set `DATABASE_URL`, `DATABASE_SYNC_URL`, `SECRET_KEY`, `FIELD_ENCRYPTION_KEY`, `CORS_ORIGINS`, and `CELERY_TASK_ALWAYS_EAGER=true`.
