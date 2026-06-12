from typing import Optional
from fastapi import Depends, HTTPException, status, Cookie
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.auth.security import decode_access_token
from app.observability import set_user_context

ROLE_HIERARCHY = {
    "Team Member": 1,
    "Team Lead": 2,
    "Admin": 3
}

async def get_current_user(
    access_token: Optional[str] = Cookie(None),
    db: Session = Depends(get_db)
) -> User:
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials not found or session expired."
        )
    
    payload = decode_access_token(access_token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalid or signature mismatch."
        )
    
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session claims."
        )
    
    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists."
        )
    
    # Guard against any local (break-glass) account that has is_approved=False.
    # SSO users are auto-approved on first login and will never hit this.
    if not user.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCOUNT_PENDING_APPROVAL"
        )
        
    # Enforce active status gate
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is no longer active."
        )

    set_user_context(user.id, user.role)
    return user

def require_role(required_role: str):
    """
    Enforces a hierarchical RBAC boundary.
    Hierarchy: Team Member < Team Lead < Admin
    """
    def role_dependency(current_user: User = Depends(get_current_user)) -> User:
        user_weight = ROLE_HIERARCHY.get(current_user.role, 0)
        required_weight = ROLE_HIERARCHY.get(required_role, 0)
        
        if user_weight < required_weight:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Requiring {required_role} or higher."
            )
        return current_user
    return role_dependency
