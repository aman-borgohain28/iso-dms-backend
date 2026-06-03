from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, AuditLog
from app.schemas import UserCreate, UserLogin, UserOut
from app.auth.security import get_password_hash, verify_password, create_access_token
from app.auth.dependencies import get_current_user

router = APIRouter(prefix="/auth", tags=["Authentication"])

@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(user_data: UserCreate, db: Session = Depends(get_db)):
    existing_user = db.query(User).filter(User.email == user_data.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email already exists."
        )
    
    hashed_pwd = get_password_hash(user_data.password)
    
    # Self-registrants are always unapproved and cannot choose 'Admin' role.
    new_user = User(
        name=user_data.name,
        email=user_data.email,
        hashed_password=hashed_pwd,
        role=user_data.role,
        is_approved=False
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    # Audit log
    audit = AuditLog(
        user_id=new_user.id,
        action="USER_REGISTER",
        detail=f"User {new_user.name} ({new_user.email}) registered requesting role '{new_user.role}'."
    )
    db.add(audit)
    db.commit()
    
    return {"message": "Registration received — awaiting admin approval."}

@router.post("/login")
def login(credentials: UserLogin, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == credentials.email).first()
    if not user or not verify_password(credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password."
        )
    
    # Verify active state
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCOUNT_DEACTIVATED"
        )
    
    # Verify approval state
    if not user.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCOUNT_PENDING_APPROVAL"
        )
    
    # Generate token
    token = create_access_token(data={"sub": str(user.id)})
    
    # HttpOnly Cookie, Lax, Secure=False for localhost development.
    # Expiration is in seconds (e.g., 480 minutes = 28800 seconds)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=False,
        max_age=28800,
        path="/"
    )
    
    # Log session access
    audit = AuditLog(
        user_id=user.id,
        action="USER_LOGIN",
        detail=f"User {user.email} logged in successfully."
    )
    db.add(audit)
    db.commit()
    
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_approved": user.is_approved,
        "is_active": user.is_active,
        "created_at": user.created_at
    }

@router.post("/logout")
def logout(response: Response, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Clear access token cookie
    response.delete_cookie(
        key="access_token",
        path="/",
        samesite="lax",
        secure=False
    )
    
    # Audit log
    audit = AuditLog(
        user_id=current_user.id,
        action="USER_LOGOUT",
        detail=f"User {current_user.email} logged out."
    )
    db.add(audit)
    db.commit()
    
    return {"message": "Logged out successfully."}

@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)):
    return current_user
