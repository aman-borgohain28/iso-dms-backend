import os
from dotenv import load_dotenv
load_dotenv()

from app.observability import init_sentry
init_sentry()

from fastapi import FastAPI, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.database import engine, Base, get_db
from app.models import User, Project, DocumentInstance
from app.schemas import DashboardStatsOut
from app.auth.dependencies import get_current_user
from app.auth.router import router as auth_router
from app.routers.projects import router as projects_router
from app.routers.admin import router as admin_router, api_router as admin_api_router
from app.routers.feedback import router as feedback_router
from app.seed import seed_db

app = FastAPI(
    title="ISO Documentation Management System API",
    description="Workflow orchestration layer over corporate mock storage (OneDrive/SharePoint).",
    version="1.0.0"
)

# CORS setup for cross-port cookie sharing
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")
allowed_origins = [origin.strip() for origin in FRONTEND_URL.split(",") if origin.strip()]

# Regex to automatically permit any localhost, 127.0.0.1, or local network private IP (192.168.x.x, 10.x.x.x, 172.x.x.x) on any port
LOCAL_DEV_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$"

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=LOCAL_DEV_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Startup hook to prepare database
@app.on_event("startup")
def on_startup():
    print("FastAPI server starting up...")
    seed_db()

# Include Routers
app.include_router(auth_router)
app.include_router(projects_router)
app.include_router(admin_router)
app.include_router(admin_api_router)
app.include_router(feedback_router)

@app.get("/")
def read_root():
    return {
        "app": "ISO Documentation Management System API",
        "status": "healthy",
        "docs": "/docs"
    }

@app.get("/dashboard/stats", response_model=DashboardStatsOut)
def get_dashboard_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Retrieve user role context
    if current_user.role in ["Admin"]:
        # Admin sees global totals
        total_projects = db.query(func.count(Project.id)).scalar()
        
        pending_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.status == "pending"
        ).scalar()
        
        in_progress_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.status == "in_progress"
        ).scalar()
        
        completed_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.status == "completed"
        ).scalar()
    else:
        # Team Members / Leads see stats for projects they belong to
        project_ids_subquery = db.query(Project.id).join(Project.members).filter(
            Project.members.any(user_id=current_user.id)
        ).subquery()
        
        total_projects = db.query(func.count(Project.id)).filter(
            Project.id.in_(project_ids_subquery)
        ).scalar()
        
        pending_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.project_id.in_(project_ids_subquery),
            DocumentInstance.status == "pending"
        ).scalar()
        
        in_progress_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.project_id.in_(project_ids_subquery),
            DocumentInstance.status == "in_progress"
        ).scalar()
        
        completed_docs = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.project_id.in_(project_ids_subquery),
            DocumentInstance.status == "completed"
        ).scalar()

    total_users = db.query(func.count(User.id)).filter(
        User.is_approved == True,
        User.is_active == True
    ).scalar()

    return DashboardStatsOut(
        total_projects=total_projects or 0,
        pending_documents=pending_docs or 0,
        in_progress_documents=in_progress_docs or 0,
        completed_documents=completed_docs or 0,
        total_users=total_users or 0
    )
