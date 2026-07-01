from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import List, Optional, Literal

# --- USER SCHEMAS ---
class UserCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=100)
    role: str = Field(..., pattern="^(Team Member|Team Lead)$")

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
    role: str = Field(..., pattern="^(Team Member|Team Lead|Admin)$")

# --- DOCUMENT SCHEMAS ---
class DocumentStatusUpdate(BaseModel):
    status: Literal["pending", "in_progress", "completed"]

class DocumentRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)

class BulkStatusUpdate(BaseModel):
    document_ids: List[int]
    status: Literal["pending", "in_progress", "completed"]

class DocumentOut(BaseModel):
    id: int
    project_id: int
    name: str
    onedrive_file_id: str
    status: str
    web_view_url: str
    is_recurring_folder: bool = False
    folder_name: Optional[str] = None
    updated_at: datetime
    updated_by_name: Optional[str] = None

    class Config:
        from_attributes = True

# --- PROJECT SCHEMAS ---
class ProjectMemberInput(BaseModel):
    user_id: int
    project_role: Optional[str] = None  # None means no role assigned

class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=100)
    project_number: Optional[str] = None
    start_date: Optional[str] = None
    project_type: Optional[str] = None
    template_set: str = Field(...)
    members: List[ProjectMemberInput] = []

class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=3, max_length=100)
    description: Optional[str] = None
    project_number: Optional[str] = None
    start_date: Optional[str] = None
    project_type: Optional[str] = None
    template_set: Optional[str] = None

class ProjectOut(BaseModel):
    id: int
    name: str
    description: Optional[str]
    template_set: str
    onedrive_folder_id: str
    created_by: int
    created_at: datetime
    is_provisioning: bool = False
    project_number: Optional[str] = None
    start_date: Optional[str] = None
    project_type: Optional[str] = None
    document_count: Optional[int] = 0
    member_count: Optional[int] = 0
    completed_document_count: Optional[int] = 0

    class Config:
        from_attributes = True

class ProjectMemberOut(BaseModel):
    user_id: int
    name: str
    email: str
    role: str
    project_role: Optional[str] = None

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
    is_provisioning: bool = False
    project_number: Optional[str] = None
    start_date: Optional[str] = None
    project_type: Optional[str] = None
    creator: UserOut
    members: List[ProjectMemberOut]
    documents: List[DocumentOut]

    class Config:
        from_attributes = True

class ProjectMemberAdd(BaseModel):
    user_id: int
    project_role: Optional[str] = None

class ProjectMemberRoleUpdate(BaseModel):
    project_role: Optional[str] = None

# --- AUDIT LOG SCHEMAS ---
class AuditLogOut(BaseModel):
    id: int
    user_id: Optional[int]
    action: str
    detail: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True

class AuditLogItemOut(BaseModel):
    id: int
    timestamp: str
    user_identity: str
    action: str
    details: Optional[str]

class AuditLogsResponse(BaseModel):
    items: List[AuditLogItemOut]
    total: int
    page: int
    per_page: int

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

# --- FEEDBACK SCHEMAS ---
class FeedbackCreate(BaseModel):
    category: Literal["general", "bug", "suggestion", "other"] = "general"
    message: str = Field(..., min_length=10, max_length=2000)

class FeedbackStatusUpdate(BaseModel):
    status: Literal["new", "reviewed", "closed"]
    admin_note: Optional[str] = Field(None, max_length=500)

class FeedbackOut(BaseModel):
    id: int
    user_id: Optional[int]
    submitted_by_name: str
    submitted_by_email: str
    category: str
    message: str
    status: str
    admin_note: Optional[str]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

