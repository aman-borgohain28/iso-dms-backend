from datetime import datetime
import logging
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func, case
from sqlalchemy.exc import IntegrityError
from typing import List
from pydantic import BaseModel
from app.database import get_db
from app.models import User, Project, ProjectMember, DocumentInstance, AuditLog
from app.schemas import ProjectCreate, ProjectOut, ProjectDetailOut, DocumentOut, ProjectMemberAdd, ProjectMemberRoleUpdate, DocumentStatusUpdate, DocumentRename, BulkStatusUpdate, ProjectUpdate
from app.auth.dependencies import get_current_user, require_role
from app.services.storage import StorageService, get_storage_service

logger = logging.getLogger("app.projects")

router = APIRouter(prefix="/projects", tags=["Projects"])

@router.get("", response_model=List[ProjectOut])
def list_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Admin sees all projects. Team Lead and Team Member only see projects they belong to.
    if current_user.role in ["Admin"]:
        projects_query = db.query(Project)
    else:
        projects_query = db.query(Project).join(ProjectMember).filter(ProjectMember.user_id == current_user.id)
    
    projects = projects_query.all()
    
    # Let's populate the document and member count for the cards
    results = []
    project_ids = [p.id for p in projects]

    # One query for doc_count and completed_doc_count together:
    doc_counts = db.query(
        DocumentInstance.project_id,
        func.count(DocumentInstance.id).label("total"),
        func.count(case((DocumentInstance.status == 'completed', 1))).label("completed"),
    ).filter(DocumentInstance.project_id.in_(project_ids)).group_by(DocumentInstance.project_id).all()

    # One query for member counts:
    mem_counts = db.query(
        ProjectMember.project_id,
        func.count(ProjectMember.id).label("total"),
    ).filter(ProjectMember.project_id.in_(project_ids)).group_by(ProjectMember.project_id).all()

    # Build lookup dicts keyed by project_id:
    doc_map = {row.project_id: (row.total, row.completed) for row in doc_counts}
    mem_map = {row.project_id: row.total for row in mem_counts}

    for proj in projects:
        doc_count, completed_doc_count = doc_map.get(proj.id, (0, 0))
        mem_count = mem_map.get(proj.id, 0)
        
        results.append(ProjectOut(
            id=proj.id,
            name=proj.name,
            description=proj.description,
            project_number=proj.project_number,
            start_date=proj.start_date,
            project_type=proj.project_type,
            template_set=proj.template_set,
            onedrive_folder_id=proj.onedrive_folder_id,
            created_by=proj.created_by,
            created_at=proj.created_at,
            is_provisioning=proj.is_provisioning,
            document_count=doc_count,
            member_count=mem_count,
            completed_document_count=completed_doc_count
        ))
        
    return results

def _provision_project(
    project_id: int,
    folder_id: str,
    template_set: str,
    emails_to_grant: list[str],
    storage_service: StorageService,
    db: Session,
) -> None:
    """
    Runs after create_project returns. Copies templates, grants permissions,
    creates DocumentInstance rows, then clears the is_provisioning flag.
    """
    try:
        copied_files = storage_service.copy_templates(folder_id, template_set)
        
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            return

        # Fetch active admin users
        admin_users = db.query(User).filter(User.role == "Admin", User.is_active == True).all()
        always_invite = {project.creator.email} | {u.email for u in admin_users}
        
        # Filter emails_to_grant to only contain owner + admins
        filtered_emails = [email for email in emails_to_grant if email in always_invite]
        storage_service.grant_permissions(folder_id, filtered_emails)

        for file_info in copied_files:
            doc = DocumentInstance(
                project_id=project_id,
                name=file_info["name"],
                onedrive_file_id=file_info["onedrive_file_id"],
                status=file_info["status"],
                web_view_url=file_info["web_view_url"],
                is_recurring_folder=file_info.get("is_recurring_folder", False),
                folder_name=file_info.get("folder_name", None),
            )
            db.add(doc)

        project.is_provisioning = False
        db.commit()

    except Exception as e:
        logger.error(f"[Provisioning] Error for project {project_id}: {e}")
        # Mark provisioning failed — set is_provisioning=False so UI doesn't spin forever
        try:
            project = db.query(Project).filter(Project.id == project_id).first()
            if project:
                project.is_provisioning = False
                db.commit()
        except Exception:
            pass

@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_role("Team Lead")),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db)
):
    # 1. Trigger storage operations to create base folder
    folder_id = storage_service.create_project_folder(payload.name)
    
    # 2. Persist Project Metadata
    new_project = Project(
        name=payload.name,
        description=None,
        project_number=payload.project_number,
        start_date=payload.start_date,
        project_type=payload.project_type,
        template_set=payload.template_set,
        onedrive_folder_id=folder_id,
        created_by=current_user.id,
        is_provisioning=True,
    )
    db.add(new_project)
    db.commit()
    db.refresh(new_project)
    
    # 3. Add Creator as the first member automatically with Project Lead role
    creator_member = ProjectMember(project_id=new_project.id, user_id=current_user.id, project_role="Project Lead")
    db.add(creator_member)

    # 4. Process selected members (only approved, active users)
    emails_to_grant = [current_user.email]
    if payload.members:
        member_user_ids = [m.user_id for m in payload.members]
        eligible_users = db.query(User).filter(
            User.id.in_(member_user_ids),
            User.is_approved == True,
            User.is_active == True,
        ).all()
        eligible_map = {u.id: u for u in eligible_users}

        for member_input in payload.members:
            u = eligible_map.get(member_input.user_id)
            if u and u.id != current_user.id:
                pm = ProjectMember(
                    project_id=new_project.id,
                    user_id=u.id,
                    project_role=member_input.project_role,
                )
                db.add(pm)
                emails_to_grant.append(u.email)
    
    db.commit()
    
    # 5. Kick off template copy + permission grant as a background task
    background_tasks.add_task(
        _provision_project,
        project_id=new_project.id,
        folder_id=folder_id,
        template_set=payload.template_set,
        emails_to_grant=emails_to_grant,
        storage_service=storage_service,
        db=db,
    )
    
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
        project_number=new_project.project_number,
        start_date=new_project.start_date,
        project_type=new_project.project_type,
        template_set=new_project.template_set,
        onedrive_folder_id=new_project.onedrive_folder_id,
        created_by=new_project.created_by,
        created_at=new_project.created_at,
        is_provisioning=True,
        document_count=0,
        member_count=len(emails_to_grant),
        completed_document_count=0
    )

def _sync_new_documents_from_sharepoint(project: Project, db: Session, storage_service: StorageService) -> None:
    try:
        # Query all existing DocumentInstance rows for this project once.
        existing_docs = db.query(DocumentInstance).filter(DocumentInstance.project_id == project.id).all()
        existing_file_ids = {d.onedrive_file_id for d in existing_docs}
        existing_folder_names = {d.folder_name for d in existing_docs if d.is_recurring_folder and d.folder_name}

        top_level_items = storage_service.list_folder_items(project.onedrive_folder_id)
        
        synced_documents = []

        for item in top_level_items:
            # 1. Root level files
            if not item["is_folder"]:
                if item["id"] not in existing_file_ids:
                    doc = DocumentInstance(
                        project_id=project.id,
                        name=item["name"],
                        onedrive_file_id=item["id"],
                        status="pending",
                        web_view_url=item["web_view_url"],
                        is_recurring_folder=False,
                        folder_name=None
                    )
                    try:
                        db.add(doc)
                        db.commit()
                        db.refresh(doc)
                        synced_documents.append(f"'{item['name']}' (root)")
                    except IntegrityError:
                        db.rollback()
            # 2. Existing recurring folders
            else:
                if item["name"] in existing_folder_names:
                    subfolder_items = storage_service.list_folder_items(item["id"])
                    for sub_item in subfolder_items:
                        if not sub_item["is_folder"]:
                            if sub_item["id"] not in existing_file_ids:
                                doc = DocumentInstance(
                                    project_id=project.id,
                                    name=sub_item["name"],
                                    onedrive_file_id=sub_item["id"],
                                    status="pending",
                                    web_view_url=sub_item["web_view_url"],
                                    is_recurring_folder=True,
                                    folder_name=item["name"]
                                )
                                try:
                                    db.add(doc)
                                    db.commit()
                                    db.refresh(doc)
                                    synced_documents.append(f"'{sub_item['name']}' (into recurring folder '{item['name']}')")
                                except IntegrityError:
                                    db.rollback()

        # Write audit log if any new files were successfully committed
        if synced_documents:
            detail_msg = f"Synced {len(synced_documents)} new document(s) from SharePoint in project '{project.name}': " + ", ".join(synced_documents)
            audit = AuditLog(
                user_id=None,  # system-triggered
                action="DOCUMENTS_SYNCED_FROM_SHAREPOINT",
                detail=detail_msg
            )
            db.add(audit)
            db.commit()

    except Exception as e:
        logger.warning(f"[Sync] SharePoint sync failed for project {project.id}: {e}")
        db.rollback()

@router.get("/{id}", response_model=ProjectDetailOut)
def get_project_details(
    id: int,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    
    # RBAC Check: Members only (unless Admin)
    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == id,
        ProjectMember.user_id == current_user.id
    ).first()
    
    if current_user.role not in ["Admin"] and not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. You are not a member of this project."
        )
    
    # Sync new documents from SharePoint
    if not project.is_provisioning:
        _sync_new_documents_from_sharepoint(project, db, storage_service)

    # Fetch members details
    associations = db.query(ProjectMember).filter(ProjectMember.project_id == id).all()

    # Collect all user IDs needed (members + creator) in one set:
    all_user_ids = {assoc.user_id for assoc in associations} | {project.created_by}

    # Single query for all of them:
    users_by_id = {
        u.id: u
        for u in db.query(User).filter(User.id.in_(all_user_ids), User.is_active == True).all()
    }

    members_data = []
    for assoc in associations:
        user = users_by_id.get(assoc.user_id)
        if user:
            members_data.append({
                "user_id": user.id,
                "name": user.name,
                "email": user.email,
                "role": user.role,
                "project_role": assoc.project_role,
            })

    creator = users_by_id.get(project.created_by)
    # The creator query previously had no is_active filter, so add a fallback:
    if creator is None:
        creator = db.query(User).filter(User.id == project.created_by).first()

    # Fetch document details
    documents_data = db.query(DocumentInstance).filter(DocumentInstance.project_id == id).all()
    
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "project_number": project.project_number,
        "start_date": project.start_date,
        "project_type": project.project_type,
        "template_set": project.template_set,
        "onedrive_folder_id": project.onedrive_folder_id,
        "created_by": project.created_by,
        "created_at": project.created_at,
        "is_provisioning": project.is_provisioning,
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
    
    if current_user.role not in ["Admin"] and not is_member:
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
    new_member = ProjectMember(
        project_id=id,
        user_id=member_data.user_id,
        project_role=member_data.project_role.strip() if member_data.project_role else None,
    )
    db.add(new_member)
    
    # Sync OneDrive permissions (only for Admins as a safety net)
    if user_to_add.role == "Admin":
        storage_service.grant_permissions(project.onedrive_folder_id, [user_to_add.email])
        
    # Always defensively add the user to the access group
    try:
        storage_service.add_user_to_access_group(user_to_add.email)
    except Exception as e:
        logger.error(f"[Add Member] Failed to add user {user_to_add.email} to access group: {e}")
    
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
    if current_user.role in ["Team Lead", "Admin"]:
        remaining_admins = (
            db.query(User)
            .join(ProjectMember, User.id == ProjectMember.user_id)
            .filter(
                ProjectMember.project_id == project_id,
                User.id != current_user.id,
                User.is_active == True,
                User.role.in_(["Team Lead", "Admin"]),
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
        
    # Check authorization: acting user must be a global Admin,
    # or a member of the project with role Team Lead or Admin
    caller_membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    
    is_project_admin = current_user.role in ["Team Lead", "Admin"] and caller_membership is not None
    is_global_admin = current_user.role in ["Admin"]
    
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
            User.role.in_(["Team Lead", "Admin"]),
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

@router.patch("/{project_id}/members/{user_id}", status_code=status.HTTP_200_OK)
def update_member_project_role(
    project_id: int,
    user_id: int,
    payload: ProjectMemberRoleUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == user_id,
    ).first()
    if not membership:
        raise HTTPException(status_code=404, detail="Member not found in this project.")

    # Authorization: any member may edit their own project role;
    # Team Lead+ who are project members may edit others'.
    is_self = current_user.id == user_id
    caller_membership = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id,
    ).first()
    can_edit_others = (
        current_user.role in ["Team Lead", "Admin"]
        and caller_membership is not None
    )
    if not (is_self or can_edit_others):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    old_role = membership.project_role
    membership.project_role = payload.project_role.strip() if payload.project_role else None

    audit = AuditLog(
        user_id=current_user.id,
        action="MEMBER_ROLE_UPDATED",
        detail=f"Updated project role for '{membership.user.name}' in project '{project.name}' from '{old_role}' to '{membership.project_role}'.",
    )
    db.add(audit)
    db.commit()

    return {"project_role": membership.project_role}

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

    is_project_admin = current_user.role in ["Team Lead", "Admin"] and membership is not None
    is_global_admin = current_user.role in ["Admin"]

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

@router.patch("/{project_id}", response_model=ProjectDetailOut)
def update_project(
    project_id: int,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    # 1. Look up project
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    # 2. Auth check
    is_global_admin = current_user.role == "Admin"
    is_team_lead_member = current_user.role == "Team Lead" and db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first() is not None

    if not (is_global_admin or is_team_lead_member):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="INSUFFICIENT_PRIVILEGES"
        )

    # 3. Provisioning check
    if project.is_provisioning:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Project is still being set up — try again once provisioning completes"
        )

    # 4. Filter update data
    update_data = payload.model_dump(exclude_unset=True)
    for field in ["onedrive_folder_id", "created_by", "created_at", "is_provisioning"]:
        update_data.pop(field, None)

    # 5. Detect changes before mutation
    changes = []
    name_changed = False

    for field, value in update_data.items():
        if isinstance(value, str):
            value = value.strip()
        
        old_value = getattr(project, field)
        if value != old_value:
            changes.append(f"{field}: '{old_value}' -> '{value}'")
            if field == "name":
                name_changed = True

    # 6. Apply external SharePoint rename BEFORE DB commit
    if name_changed:
        new_name = update_data["name"].strip()
        storage_service.rename_folder(project.onedrive_folder_id, new_name)

    # 7. Apply mutations to DB and create AuditLog if there are changes
    if changes:
        for field, value in update_data.items():
            if isinstance(value, str):
                value = value.strip()
            setattr(project, field, value)

        detail_str = "; ".join(changes)
        if name_changed:
            detail_str += " (SharePoint folder renamed)"

        audit = AuditLog(
            user_id=current_user.id,
            action="PROJECT_UPDATED",
            detail=detail_str
        )
        db.add(audit)
        db.commit()
        db.refresh(project)

    # 8. Re-query project with details (matching get_project_details query logic)
    associations = db.query(ProjectMember).filter(ProjectMember.project_id == project.id).all()
    all_user_ids = {assoc.user_id for assoc in associations} | {project.created_by}
    users_by_id = {
        u.id: u
        for u in db.query(User).filter(User.id.in_(all_user_ids), User.is_active == True).all()
    }

    members_data = []
    for assoc in associations:
        user_obj = users_by_id.get(assoc.user_id)
        if user_obj:
            members_data.append({
                "user_id": user_obj.id,
                "name": user_obj.name,
                "email": user_obj.email,
                "role": user_obj.role,
                "project_role": assoc.project_role,
            })

    creator = users_by_id.get(project.created_by)
    if creator is None:
        creator = db.query(User).filter(User.id == project.created_by).first()

    documents_data = db.query(DocumentInstance).filter(DocumentInstance.project_id == project.id).all()

    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "project_number": project.project_number,
        "start_date": project.start_date,
        "project_type": project.project_type,
        "template_set": project.template_set,
        "onedrive_folder_id": project.onedrive_folder_id,
        "created_by": project.created_by,
        "created_at": project.created_at,
        "is_provisioning": project.is_provisioning,
        "creator": creator,
        "members": members_data,
        "documents": documents_data
    }

@router.patch("/{project_id}/documents/bulk-status", response_model=List[DocumentOut])
def bulk_update_document_status(
    project_id: int,
    payload: BulkStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    valid_docs = db.query(DocumentInstance).filter(
        DocumentInstance.id.in_(payload.document_ids),
        DocumentInstance.project_id == project_id
    ).all()

    valid_ids = [d.id for d in valid_docs]

    if not valid_ids:
        return []

    now = datetime.utcnow()
    db.query(DocumentInstance).filter(
        DocumentInstance.id.in_(valid_ids)
    ).update(
        {
            DocumentInstance.status: payload.status,
            DocumentInstance.updated_at: now,
            DocumentInstance.updated_by_user_id: current_user.id,
            DocumentInstance.updated_by_name: current_user.name
        },
        synchronize_session='fetch'
    )

    n = len(valid_ids)
    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_BULK_STATUS_CHANGED",
        detail=f"User '{current_user.name}' bulk-updated {n} documents to '{payload.status}' in project '{project.name}'."
    )
    db.add(audit)
    db.commit()

    # Fetch fresh copies from session
    updated_docs = db.query(DocumentInstance).filter(DocumentInstance.id.in_(valid_ids)).all()
    return updated_docs


@router.patch("/{project_id}/documents/{document_id}", response_model=DocumentOut)
def update_document_status(
    project_id: int,
    document_id: int,
    payload: DocumentStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    document = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id
    ).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="INSUFFICIENT_PRIVILEGES"
        )

    old_status = document.status
    new_status = payload.status

    if new_status == old_status:
        return document

    document.status = new_status
    document.updated_at = datetime.utcnow()
    document.updated_by_user_id = current_user.id
    document.updated_by_name = current_user.name

    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_STATUS_CHANGED",
        detail=f"User '{current_user.name}' changed status of document '{document.name}' in project '{project.name}' from '{old_status}' to '{new_status}'"
    )
    db.add(audit)
    db.commit()
    db.refresh(document)

    return document

@router.patch("/{project_id}/documents/{document_id}/rename", response_model=DocumentOut)
def rename_document(
    project_id: int,
    document_id: int,
    payload: DocumentRename,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    document = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id,
    ).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id,
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    old_name = document.name
    document.name = payload.name.strip()

    # Sync the rename to SharePoint before committing the DB so both stay
    # consistent — if Graph raises, the DB transaction is never committed.
    storage_service.rename_file(document.onedrive_file_id, document.name)

    document.updated_at = datetime.utcnow()
    document.updated_by_user_id = current_user.id
    document.updated_by_name = current_user.name

    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_RENAMED",
        detail=f"User '{current_user.name}' renamed document '{old_name}' to '{document.name}' in project '{project.name}'.",
    )
    db.add(audit)
    db.commit()
    db.refresh(document)
    return document

@router.post("/{project_id}/documents/{document_id}/copy-recurring", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def copy_recurring_document(
    project_id: int,
    document_id: int,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    # The source document must be a recurring folder type
    source_doc = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id,
        DocumentInstance.is_recurring_folder == True,
    ).first()
    if not source_doc:
        raise HTTPException(status_code=404, detail="Recurring document not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id,
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    # Find the oldest document in this folder group (by id) to recover the original extension.
    oldest_doc = db.query(DocumentInstance).filter(
        DocumentInstance.project_id == project_id,
        DocumentInstance.folder_name == source_doc.folder_name,
    ).order_by(DocumentInstance.id.asc()).first()

    # Extract the extension from the oldest document — it has the canonical template extension.
    oldest_name = oldest_doc.name if oldest_doc else source_doc.name
    if "." in oldest_name:
        _, ext = oldest_name.rsplit(".", 1)
    else:
        ext = ""

    # Count existing copies to determine the next number.
    existing_copies = db.query(DocumentInstance).filter(
        DocumentInstance.project_id == project_id,
        DocumentInstance.folder_name == source_doc.folder_name,
    ).count()

    # New copy name is always derived from folder_name + count, never from source_doc.name.
    copy_number = existing_copies + 1
    new_filename = f"{source_doc.folder_name}_{copy_number}.{ext}" if ext else f"{source_doc.folder_name}_{copy_number}"

    # Used as the `original_filename` argument to the storage service — should be the actual template file in the SharePoint folder.
    original_name = oldest_name

    file_info = storage_service.copy_recurring_template(
        project_folder_id=project.onedrive_folder_id,
        subfolder_name=source_doc.folder_name,
        template_set=project.template_set,
        original_filename=original_name,
        new_filename=new_filename,
    )

    new_doc = DocumentInstance(
        project_id=project_id,
        name=new_filename,
        onedrive_file_id=file_info["onedrive_file_id"],
        status="pending",
        web_view_url=file_info["web_view_url"],
        is_recurring_folder=True,
        folder_name=source_doc.folder_name,
        updated_by_user_id=current_user.id,
        updated_by_name=current_user.name,
    )
    db.add(new_doc)

    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_COPY_CREATED",
        detail=f"User '{current_user.name}' created a new copy '{new_filename}' in recurring folder '{source_doc.folder_name}' of project '{project.name}'.",
    )
    db.add(audit)
    db.commit()
    db.refresh(new_doc)
    return new_doc

@router.post("/{project_id}/documents/{document_id}/convert-to-recurring", response_model=DocumentOut)
def convert_document_to_recurring(
    project_id: int,
    document_id: int,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    """
    Converts a flat document into a recurring folder.

    - Creates a subfolder in SharePoint named after the file (without extension).
    - Moves the file into that subfolder.
    - Sets is_recurring_folder=True and folder_name on the DocumentInstance.

    Only project members and Admins may do this.
    Recurring folder documents are already recurring and are rejected.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    document = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id,
    ).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    if document.is_recurring_folder:
        raise HTTPException(status_code=400, detail="Document is already a recurring folder.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id,
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    # Derive folder name from the file name (strip extension)
    file_name = document.name
    folder_name = file_name.rsplit(".", 1)[0] if "." in file_name else file_name

    # Call storage service — creates subfolder + moves file
    result = storage_service.convert_to_recurring_folder(
        project_folder_id=project.onedrive_folder_id,
        file_id=document.onedrive_file_id,
        file_name=file_name,
    )

    # Update the DocumentInstance in-place
    document.is_recurring_folder = True
    document.folder_name = folder_name
    document.onedrive_file_id = result["onedrive_file_id"]
    document.web_view_url = result["web_view_url"]
    document.updated_at = datetime.utcnow()
    document.updated_by_user_id = current_user.id
    document.updated_by_name = current_user.name

    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_CONVERTED_TO_RECURRING",
        detail=f"User '{current_user.name}' converted document '{file_name}' to a recurring folder in project '{project.name}'.",
    )
    db.add(audit)
    db.commit()
    db.refresh(document)
    return document

@router.delete("/{project_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    project_id: int,
    document_id: int,
    delete_folder: bool = False,   # NEW — query param, defaults to False
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    document = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id
    ).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    if delete_folder:
        # User is trying to delete the entire recurring folder.
        # Only valid for recurring-folder documents.
        if not document.is_recurring_folder:
            raise HTTPException(status_code=400, detail="NOT_A_RECURRING_FOLDER")

        sibling_count = db.query(func.count(DocumentInstance.id)).filter(
            DocumentInstance.project_id == project_id,
            DocumentInstance.folder_name == document.folder_name,
            DocumentInstance.id != document_id,
        ).scalar() or 0

        if sibling_count > 0:
            raise HTTPException(status_code=400, detail="FOLDER_HAS_COPIES")

        # Delete the SharePoint subfolder (cascades to the file inside).
        storage_service.delete_folder(document.onedrive_file_id)
    else:
        # User is deleting an individual file — works for both standalone documents
        # and individual copies inside a recurring folder.
        storage_service.delete_file(document.onedrive_file_id)

    doc_name = document.name
    db.delete(document)

    audit_detail = (
        f"User '{current_user.name}' deleted folder '{document.folder_name}' from project '{project.name}'."
        if delete_folder
        else f"User '{current_user.name}' deleted document '{doc_name}' from project '{project.name}'."
    )

    audit = AuditLog(
        user_id=current_user.id,
        action="FOLDER_DELETED" if delete_folder else "DOCUMENT_DELETED",
        detail=audit_detail,
    )
    db.add(audit)
    db.commit()

    return

@router.post("/{project_id}/documents/{document_id}/create-version", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def create_document_version(
    project_id: int,
    document_id: int,
    current_user: User = Depends(get_current_user),
    storage_service: StorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
):
    import re
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    source_doc = db.query(DocumentInstance).filter(
        DocumentInstance.id == document_id,
        DocumentInstance.project_id == project_id,
    ).first()
    if not source_doc or not source_doc.is_recurring_folder:
        raise HTTPException(status_code=404, detail="Recurring document not found.")

    is_member = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == current_user.id,
    ).first()
    is_global_admin = current_user.role in ["Admin"]

    if not (is_member or is_global_admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="INSUFFICIENT_PRIVILEGES")

    original_name = source_doc.name
    # Strip existing _vN suffix to always derive from the true base
    base_name = re.sub(r'_v\d+$', '', original_name.rsplit('.', 1)[0]) if '.' in original_name else re.sub(r'_v\d+$', '', original_name)
    ext = original_name.rsplit('.', 1)[1] if '.' in original_name else ''
    existing_count = db.query(DocumentInstance).filter(
        DocumentInstance.project_id == project_id,
        DocumentInstance.folder_name == source_doc.folder_name,
    ).count()
    new_filename = f"{base_name}_v{existing_count + 1}.{ext}" if ext else f"{base_name}_v{existing_count + 1}"

    file_info = storage_service.create_file_version(
        source_file_id=source_doc.onedrive_file_id,
        subfolder_name=source_doc.folder_name,
        new_filename=new_filename,
        project_folder_id=project.onedrive_folder_id
    )

    new_doc = DocumentInstance(
        project_id=project_id,
        name=new_filename,
        onedrive_file_id=file_info["onedrive_file_id"],
        status="pending",
        web_view_url=file_info["web_view_url"],
        is_recurring_folder=True,
        folder_name=source_doc.folder_name,
        updated_by_user_id=current_user.id,
        updated_by_name=current_user.name,
    )
    db.add(new_doc)

    audit = AuditLog(
        user_id=current_user.id,
        action="DOCUMENT_VERSION_CREATED",
        detail=f"User '{current_user.name}' created version '{new_filename}' from '{original_name}' in folder '{source_doc.folder_name}' of project '{project.name}'."
    )
    db.add(audit)
    db.commit()
    db.refresh(new_doc)
    return new_doc

