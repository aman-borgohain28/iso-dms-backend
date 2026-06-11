from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from app.database import get_db
from app.models import User, Feedback, AuditLog
from app.schemas import FeedbackCreate, FeedbackStatusUpdate, FeedbackOut
from app.auth.dependencies import get_current_user, require_role

router = APIRouter(prefix="/feedback", tags=["Feedback"])


@router.post("", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    payload: FeedbackCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    entry = Feedback(
        user_id=current_user.id,
        submitted_by_name=current_user.name,
        submitted_by_email=current_user.email,
        category=payload.category,
        message=payload.message,
        status="new",
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.get("", response_model=List[FeedbackOut])
def list_feedback(
    status_filter: Optional[str] = Query(None, alias="status"),
    category: Optional[str] = Query(None),
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db),
):
    q = db.query(Feedback)
    if status_filter:
        q = q.filter(Feedback.status == status_filter)
    if category:
        q = q.filter(Feedback.category == category)
    return q.order_by(Feedback.created_at.desc()).all()


@router.patch("/{feedback_id}", response_model=FeedbackOut)
def update_feedback_status(
    feedback_id: int,
    payload: FeedbackStatusUpdate,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db),
):
    entry = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Feedback not found.")
    entry.status = payload.status
    if payload.admin_note is not None:
        entry.admin_note = payload.admin_note
    audit = AuditLog(
        user_id=current_user.id,
        action="FEEDBACK_STATUS_UPDATED",
        detail=f"Admin '{current_user.name}' set feedback #{feedback_id} to '{payload.status}'.",
    )
    db.add(audit)
    db.commit()
    db.refresh(entry)
    return entry


@router.delete("/{feedback_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_feedback(
    feedback_id: int,
    current_user: User = Depends(require_role("Admin")),
    db: Session = Depends(get_db),
):
    entry = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Feedback not found.")
    db.delete(entry)
    db.commit()
    return None
