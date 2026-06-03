from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import List, Optional

# --- USER SCHEMAS ---
class UserCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=100)
    role: str = Field(..., pattern="^(Team Member|Team Lead|Manager)$")

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str
    is_approved: bool
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True

class UserRoleUpdate(BaseModel):
    role: str = Field(..., pattern="^(Team Member|Team Lead|Manager|Admin)$")

# --- DOCUMENT SCHEMAS ---
class DocumentOut(BaseModel):
    id: int
    project_id: int
    name: str
    onedrive_file_id: str
    status: str
    web_view_url: str
    updated_at: datetime

    class Config:
        from_attributes = True

# --- PROJECT SCHEMAS ---
class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=100)
    description: Optional[str] = None
    template_set: str = Field(...)
    member_ids: List[int] = []

class ProjectOut(BaseModel):
    id: int
    name: str
    description: Optional[str]
    template_set: str
    onedrive_folder_id: str
    created_by: int
    created_at: datetime
    document_count: Optional[int] = 0
    member_count: Optional[int] = 0

    class Config:
        from_attributes = True

class ProjectMemberOut(BaseModel):
    user_id: int
    name: str
    email: str
    role: str

    class Config:
        from_attributes = True

class ProjectDetailOut(BaseModel):
    id: int
    name: str
    description: Optional[str]
    template_set: str
    onedrive_folder_id: str
    created_by: int
    created_at: datetime
    creator: UserOut
    members: List[ProjectMemberOut]
    documents: List[DocumentOut]

    class Config:
        from_attributes = True

class ProjectMemberAdd(BaseModel):
    user_id: int

# --- AUDIT LOG SCHEMAS ---
class AuditLogOut(BaseModel):
    id: int
    user_id: Optional[int]
    action: str
    detail: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True

# --- TEMPLATE SCHEMAS ---
class TemplateMetadataOut(BaseModel):
    id: int
    template_set: str
    name: str
    description: Optional[str]

    class Config:
        from_attributes = True

# --- DASHBOARD SCHEMAS ---
class DashboardStatsOut(BaseModel):
    total_projects: int
    pending_documents: int
    in_progress_documents: int
    completed_documents: int
    total_users: int
