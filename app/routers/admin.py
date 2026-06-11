from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from app.database import get_db
from app.models import User, AuditLog
from app.schemas import UserOut, UserRoleUpdate, AuditLogsResponse
from app.auth.dependencies import require_role

router = APIRouter(prefix="/admin", tags=["Admin Operations"])
api_router = APIRouter(prefix="/api/admin", tags=["Admin Operations"])

@router.get("/users/pending", response_model=List[UserOut])
def get_pending_users(
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    pending = db.query(User).filter(User.is_approved == False, User.is_active == True).all()
    return pending

@router.patch("/users/{id}/approve")
def approve_user(
    id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.id == id, User.is_active == True).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found or is deactivated.")
        
    if user.is_approved:
        return {"message": f"User {user.name} is already approved."}
        
    user.is_approved = True
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="USER_APPROVE",
        detail=f"Approved user registration for {user.name} ({user.email}) as role '{user.role}'."
    )
    db.add(audit)
    db.commit()
    
    return {"message": f"User {user.name} has been successfully approved."}

@router.patch("/users/{id}/reject")
def reject_user(
    id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.id == id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
        
    user_name = user.name
    user_email = user.email
    
    # Delete the user registration to clean up local resources
    db.delete(user)
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="USER_REJECT",
        detail=f"Rejected registration request for {user_name} ({user_email})."
    )
    db.add(audit)
    db.commit()
    
    return {"message": f"Registration request for {user_name} rejected and deleted."}

# Additional general endpoint helper to list all approved users for multi-select project members dropdown
@router.get("/users/approved", response_model=List[UserOut])
def get_approved_users(
    current_user: User = Depends(require_role("Team Lead")),
    db: Session = Depends(get_db)
):
    # Returns approved users that are not the current user, useful for members selector
    users = db.query(User).filter(
        User.is_approved == True,
        User.is_active == True,
        User.id != current_user.id
    ).all()
    return users

# --- NEW ACTIVE USER MANAGEMENT ENDPOINTS ---

@router.get("/users", response_model=List[UserOut])
def get_active_users(
    role: Optional[str] = None,
    search: Optional[str] = None,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    query = db.query(User).filter(User.is_approved == True, User.is_active == True)
    if role and role != "All":
        query = query.filter(User.role == role)
    if search:
        search_filter = f"%{search}%"
        query = query.filter((User.name.ilike(search_filter)) | (User.email.ilike(search_filter)))
    return query.all()

@router.patch("/users/{id}/role", response_model=UserOut)
def change_user_role(
    id: int,
    payload: UserRoleUpdate,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    # Safeguard 1: No self-action
    if current_user.id == id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CANNOT_MODIFY_SELF"
        )
        
    user = db.query(User).filter(User.id == id, User.is_active == True).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found or is deactivated.")
        
    old_role = user.role
    new_role = payload.role
    
    if old_role == new_role:
        return user
        
    # Safeguard 2: Preserve last admin
    if old_role == "Admin" and new_role != "Admin":
        admin_count = db.query(func.count(User.id)).filter(User.role == "Admin", User.is_active == True).scalar()
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CANNOT_REMOVE_LAST_ADMIN"
            )
            
    user.role = new_role
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="ROLE_CHANGE",
        detail=f"Changed user {user.name} ({user.email}) role from '{old_role}' to '{new_role}'."
    )
    db.add(audit)
    db.commit()
    db.refresh(user)
    return user

@router.delete("/users/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    # Safeguard 1: No self-action
    if current_user.id == id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CANNOT_MODIFY_SELF"
        )
        
    user = db.query(User).filter(User.id == id, User.is_active == True).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found or already deactivated.")
        
    # Safeguard 2: Preserve last admin
    if user.role == "Admin":
        admin_count = db.query(func.count(User.id)).filter(User.role == "Admin", User.is_active == True).scalar()
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CANNOT_REMOVE_LAST_ADMIN"
            )
            
    # Soft delete: set is_active = False
    user.is_active = False
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="USER_DEACTIVATE",
        detail=f"Soft-deleted user {user.name} ({user.email}). Account deactivated."
    )
    db.add(audit)
    db.commit()
    
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.get("/users/deactivated", response_model=List[UserOut])
def get_deactivated_users(
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    return db.query(User).filter(User.is_active == False).order_by(User.created_at.desc()).all()

@router.patch("/users/{id}/restore", response_model=UserOut)
def restore_user(
    id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.id == id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
        
    if user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="USER_ALREADY_ACTIVE"
        )
        
    user.is_active = True
    user.is_approved = True
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="USER_RESTORE",
        detail=f"Restored account for user {user.name} ({user.email}). Account reactivated and approved."
    )
    db.add(audit)
    db.commit()
    db.refresh(user)
    
    return user


@router.delete("/users/{id}/permanent", status_code=status.HTTP_204_NO_CONTENT)
def permanently_delete_user(
    id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db),
):
    # Safeguard 1: No self-action
    if current_user.id == id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CANNOT_MODIFY_SELF",
        )

    user = db.query(User).filter(User.id == id, User.is_active == False).first()
    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found or is not deactivated.",
        )

    # Safeguard 2: Block hard-delete if this is the last Admin
    if user.role == "Admin":
        admin_count = db.query(func.count(User.id)).filter(
            User.role == "Admin", User.is_active == True
        ).scalar()
        if admin_count <= 0:
            # No active admins at all — this deactivated admin may be the only one ever
            # Count all admins including deactivated
            total_admin_count = db.query(func.count(User.id)).filter(
                User.role == "Admin"
            ).scalar()
            if total_admin_count <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="CANNOT_DELETE_LAST_ADMIN",
                )

    user_name = user.name
    user_email = user.email
    user_role = user.role

    # Hard delete — audit logs survive via SET NULL on user_id FK
    db.delete(user)

    audit = AuditLog(
        user_id=current_user.id,
        action="USER_PERMANENT_DELETE",
        detail=f"Permanently deleted deactivated account for {user_name} ({user_email}, role: {user_role}).",
    )
    db.add(audit)
    db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/audit-logs", response_model=AuditLogsResponse)
@api_router.get("/audit-logs", response_model=AuditLogsResponse)
def get_audit_logs(
    page: int = 1,
    per_page: int = 50,
    action: Optional[str] = None,
    email: Optional[str] = None,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db)
):
    offset = (page - 1) * per_page
    
    query = db.query(AuditLog)
    
    if action:
        query = query.filter(AuditLog.action == action)
        
    if email:
        query = query.outerjoin(User).filter(
            (User.email == email) | (AuditLog.detail.like(f"%{email}%"))
        )
        
    total = query.count()
    
    logs = query.order_by(AuditLog.created_at.desc()).offset(offset).limit(per_page).all()
    
    items = []
    for log in logs:
        user_identity = "System"
        if log.user:
            user_identity = log.user.email
        else:
            import re
            match = re.search(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', log.detail or '')
            if match:
                user_identity = match.group(0)
                
        items.append({
            "id": log.id,
            "timestamp": log.created_at.isoformat() if log.created_at else None,
            "user_identity": user_identity,
            "action": log.action,
            "details": log.detail
        })
        
    return {
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page
    }
