from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List
from pydantic import BaseModel
from app.database import get_db
from app.models import User, Project, ProjectMember, DocumentInstance, AuditLog
from app.schemas import ProjectCreate, ProjectOut, ProjectDetailOut, DocumentOut, ProjectMemberAdd
from app.auth.dependencies import get_current_user, require_role
from app.services.storage import StorageService, get_storage_service

router = APIRouter(prefix="/projects", tags=["Projects"])

@router.get("", response_model=List[ProjectOut])
def list_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Manager and Admin see all projects. Team Lead and Team Member only see projects they belong to.
    if current_user.role in ["Manager", "Admin"]:
        projects_query = db.query(Project)
    else:
        projects_query = db.query(Project).join(ProjectMember).filter(ProjectMember.user_id == current_user.id)
    
    projects = projects_query.all()
    
    # Let's populate the document and member count for the cards
    results = []
    for proj in projects:
        doc_count = db.query(func.count(DocumentInstance.id)).filter(DocumentInstance.project_id == proj.id).scalar()
        mem_count = db.query(func.count(ProjectMember.id)).filter(ProjectMember.project_id == proj.id).scalar()
        
        results.append(ProjectOut(
            id=proj.id,
            name=proj.name,
            description=proj.description,
            template_set=proj.template_set,
            onedrive_folder_id=proj.onedrive_folder_id,
            created_by=proj.created_by,
            created_at=proj.created_at,
            document_count=doc_count,
            member_count=mem_count
        ))
        
    return results

@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(require_role("Team Lead")),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db)
):
    # 1. Trigger storage operations to create base folder
    folder_id = storage_service.create_project_folder(payload.name)
    
    # 2. Persist Project Metadata
    new_project = Project(
        name=payload.name,
        description=payload.description,
        template_set=payload.template_set,
        onedrive_folder_id=folder_id,
        created_by=current_user.id
    )
    db.add(new_project)
    db.commit()
    db.refresh(new_project)
    
    # 3. Add Creator as the first member automatically
    creator_member = ProjectMember(project_id=new_project.id, user_id=current_user.id)
    db.add(creator_member)
    
    # 4. Process selected members (only approved ones)
    emails_to_grant = [current_user.email]
    if payload.member_ids:
        # Fetch verified approved active users
        eligible_users = db.query(User).filter(
            User.id.in_(payload.member_ids),
            User.is_approved == True,
            User.is_active == True
        ).all()
        
        for user in eligible_users:
            if user.id != current_user.id:  # Avoid duplication
                member = ProjectMember(project_id=new_project.id, user_id=user.id)
                db.add(member)
                emails_to_grant.append(user.email)
    
    db.commit()
    
    # 5. Storage operations: copy template files and grant permissions
    copied_files = storage_service.copy_templates(folder_id, payload.template_set)
    storage_service.grant_permissions(folder_id, emails_to_grant)
    
    # 6. Map copied templates to DocumentInstance rows
    for file_info in copied_files:
        doc = DocumentInstance(
            project_id=new_project.id,
            name=file_info["name"],
            onedrive_file_id=file_info["onedrive_file_id"],
            status=file_info["status"],
            web_view_url=file_info["web_view_url"]
        )
        db.add(doc)
    
    # 7. Write audit logs
    audit = AuditLog(
        user_id=current_user.id,
        action="PROJECT_CREATE",
        detail=f"Created project '{payload.name}' with template set '{payload.template_set}'. Created OneDrive folder {folder_id}."
    )
    db.add(audit)
    
    db.commit()
    
    return ProjectOut(
        id=new_project.id,
        name=new_project.name,
        description=new_project.description,
        template_set=new_project.template_set,
        onedrive_folder_id=new_project.onedrive_folder_id,
        created_by=new_project.created_by,
        created_at=new_project.created_at,
        document_count=len(copied_files),
        member_count=len(emails_to_grant)
    )

@router.get("/{id}", response_model=ProjectDetailOut)
def get_project_details(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    
    # RBAC Check: Members only (unless Admin/Manager)
    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == id,
        ProjectMember.user_id == current_user.id
    ).first()
    
    if current_user.role not in ["Manager", "Admin"] and not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. You are not a member of this project."
        )
    
    # Fetch members details
    members_data = []
    associations = db.query(ProjectMember).filter(ProjectMember.project_id == id).all()
    for assoc in associations:
        user = db.query(User).filter(User.id == assoc.user_id, User.is_active == True).first()
        if user:
            members_data.append({
                "user_id": user.id,
                "name": user.name,
                "email": user.email,
                "role": user.role
            })
            
    # Fetch document details
    documents_data = db.query(DocumentInstance).filter(DocumentInstance.project_id == id).all()
    
    # Fetch creator
    creator = db.query(User).filter(User.id == project.created_by).first()
    
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "template_set": project.template_set,
        "onedrive_folder_id": project.onedrive_folder_id,
        "created_by": project.created_by,
        "created_at": project.created_at,
        "creator": creator,
        "members": members_data,
        "documents": documents_data
    }

@router.get("/{id}/documents", response_model=List[DocumentOut])
def get_project_documents(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    
    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == id,
        ProjectMember.user_id == current_user.id
    ).first()
    
    if current_user.role not in ["Manager", "Admin"] and not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. You are not a member of this project."
        )
        
    documents = db.query(DocumentInstance).filter(DocumentInstance.project_id == id).all()
    return documents

@router.post("/{id}/members", status_code=status.HTTP_200_OK)
def add_project_member(
    id: int,
    member_data: ProjectMemberAdd,
    current_user: User = Depends(require_role("Team Lead")),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
        
    # Check if the user to add is valid, approved and active
    user_to_add = db.query(User).filter(
        User.id == member_data.user_id,
        User.is_approved == True,
        User.is_active == True
    ).first()
    if not user_to_add:
        raise HTTPException(status_code=400, detail="User to add does not exist, is deactivated, or is not approved.")
        
    # Check if they are already a member
    already_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == id,
        ProjectMember.user_id == member_data.user_id
    ).first()
    
    if already_member:
        return {"message": f"User is already a member of project '{project.name}'."}
        
    # Add member
    new_member = ProjectMember(project_id=id, user_id=member_data.user_id)
    db.add(new_member)
    
    # Sync OneDrive mock permissions (granting access to new email)
    storage_service.grant_permissions(project.onedrive_folder_id, [user_to_add.email])
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="MEMBER_ADD",
        detail=f"Added member {user_to_add.name} ({user_to_add.email}) to project '{project.name}'."
    )
    db.add(audit)
    db.commit()
    
    return {"message": f"Member {user_to_add.name} added successfully."}

@router.delete("/{project_id}/members/me", status_code=status.HTTP_204_NO_CONTENT)
def exit_project(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
        
    membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    if not membership:
        raise HTTPException(status_code=404, detail="NOT_A_MEMBER")
        
    # Apply the last-administrator safeguard
    if current_user.role in ["Team Lead", "Manager", "Admin"]:
        remaining_admins = (
            db.query(User)
            .join(ProjectMember, User.id == ProjectMember.user_id)
            .filter(
                ProjectMember.project_id == project_id,
                User.id != current_user.id,
                User.is_active == True,
                User.role.in_(["Team Lead", "Manager", "Admin"]),
            )
            .count()
        )
        if remaining_admins == 0:
            raise HTTPException(
                status_code=400,
                detail="LAST_PROJECT_ADMINISTRATOR"
            )
            
    db.delete(membership)
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="PROJECT_MEMBER_LEFT",
        detail=f"User {current_user.name} ({current_user.email}, role: {current_user.role}) voluntarily left project '{project.name}'."
    )
    db.add(audit)
    db.commit()
    return None

@router.delete("/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_project_member(
    project_id: int,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
        
    user_to_remove = db.query(User).filter(User.id == user_id).first()
    if not user_to_remove:
        raise HTTPException(status_code=404, detail="User not found.")
        
    membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == user_id
    ).first()
    if not membership:
        raise HTTPException(status_code=404, detail="NOT_A_MEMBER")
        
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="CANNOT_REMOVE_SELF")
        
    # Check authorization: acting user must be a global Manager/Admin,
    # or a member of the project with role Team Lead, Manager, or Admin
    caller_membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    
    is_project_admin = current_user.role in ["Team Lead", "Manager", "Admin"] and caller_membership is not None
    is_global_admin = current_user.role in ["Admin", "Manager"]
    
    if not (is_project_admin or is_global_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. You do not have permission to manage this project's members."
        )
        
    # Apply the last-administrator safeguard
    remaining_admins = (
        db.query(User)
        .join(ProjectMember, User.id == ProjectMember.user_id)
        .filter(
            ProjectMember.project_id == project_id,
            User.id != user_id,
            User.is_active == True,
            User.role.in_(["Team Lead", "Manager", "Admin"]),
        )
        .count()
    )
    if remaining_admins == 0:
        raise HTTPException(
            status_code=400,
            detail="LAST_PROJECT_ADMINISTRATOR"
        )
        
    db.delete(membership)
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="PROJECT_MEMBER_REMOVED",
        detail=f"Removed member {user_to_remove.name} ({user_to_remove.email}, role: {user_to_remove.role}) from project '{project.name}' by acting admin {current_user.name}."
    )
    db.add(audit)
    db.commit()
    return None

class ProjectDeleteRequest(BaseModel):
    confirmation_name: str

@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int,
    payload: ProjectDeleteRequest,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db)
):
    # 1. Look up the project
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    # 2. Run the authorization check
    membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()

    is_project_admin = current_user.role in ["Team Lead", "Manager", "Admin"] and membership is not None
    is_global_admin = current_user.role in ["Admin", "Manager"]

    if not (is_project_admin or is_global_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="INSUFFICIENT_PRIVILEGES"
        )

    # 3. Compare confirmation_name (case-sensitive exact match)
    if payload.confirmation_name != project.name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="NAME_MISMATCH"
        )

    # 4. Capture stats before deletion
    proj_name = project.name
    proj_template = project.template_set
    proj_onedrive_folder_id = project.onedrive_folder_id
    doc_count = db.query(func.count(DocumentInstance.id)).filter(DocumentInstance.project_id == project_id).scalar() or 0
    mem_count = db.query(func.count(ProjectMember.id)).filter(ProjectMember.project_id == project_id).scalar() or 0

    # 5. Call storage.delete_project_folder
    storage_service.delete_project_folder(proj_onedrive_folder_id)

    # 6. Hard-delete the project (SQLite cascades take care of documents and members automatically)
    db.delete(project)

    # 7. Write audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="PROJECT_DELETED",
        detail=f"Permanently deleted project '{proj_name}' (template: {proj_template}, documents: {doc_count}, members: {mem_count}) by acting user '{current_user.name}'."
    )
    db.add(audit)

    db.commit()
    return None
