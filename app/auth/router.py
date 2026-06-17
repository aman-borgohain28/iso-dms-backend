import os
import secrets
import logging
from fastapi import APIRouter, Depends, HTTPException, Response, status, Request
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, AuditLog
from app.schemas import UserLogin, UserOut
from app.auth.security import get_password_hash, verify_password, create_access_token
from app.auth.dependencies import get_current_user
from app.auth.microsoft import get_auth_url, exchange_code, get_entra_user
from app.services.storage import get_storage_service

logger = logging.getLogger("app.auth")

router = APIRouter(prefix="/auth", tags=["Authentication"])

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


@router.get("/microsoft/login")
def microsoft_login(request: Request):
    import base64, json
    referer = request.headers.get("referer", "")
    origin = referer.rstrip("/login").rstrip("/") if referer else os.getenv("FRONTEND_URL", "http://localhost:3000").split(",")[0].strip()
    payload = {"nonce": secrets.token_urlsafe(16), "origin": origin}
    state = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    auth_url = get_auth_url(state=state)
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=auth_url)


@router.get("/microsoft/callback")
def microsoft_callback(
    code: str,
    state: str,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Handle the OAuth callback from Microsoft.
    1. Exchange code for tokens.
    2. Fetch Entra user profile.
    3. Upsert the User row (create if first login, find if returning).
    4. Issue our JWT cookie.
    5. Redirect to /dashboard (SSO users are approved automatically on first login).
    """
    from fastapi.responses import RedirectResponse as RR

    # Determine frontend base URL for redirects
    try:
        import base64, json
        decoded = json.loads(base64.urlsafe_b64decode(state.encode()).decode())
        frontend_url = decoded.get("origin", os.getenv("FRONTEND_URL", "http://localhost:3000").split(",")[0].strip())
    except Exception:
        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").split(",")[0].strip()

    try:
        token_result = exchange_code(code)
        entra_profile = get_entra_user(token_result["access_token"])
    except Exception as e:
        # On any Microsoft-side failure, bounce to login with an error param
        return RR(url=f"{frontend_url}/login?error=sso_failed")

    email = entra_profile["email"]
    name  = entra_profile["name"]

    if not email:
        return RR(url=f"{frontend_url}/login?error=no_email")

    # Upsert user
    user = db.query(User).filter(User.email == email).first()

    if user is None:
        # First login — create account with immediate access (SSO auto-approval)
        user = User(
            name=name,
            email=email,
            hashed_password="",   # SSO users have no local password
            role="Team Member",   # default role; admin can promote
            is_approved=True,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        try:
            storage = get_storage_service()
            storage.add_user_to_access_group(user.email)
        except Exception as e:
            logger.error(f"[SSO Callback] Failed to add new user {user.email} to access group: {e}")

        audit = AuditLog(
            user_id=user.id,
            action="USER_REGISTER",
            detail=f"First SSO login for {name} ({email}). Account created and activated automatically.",
        )
        db.add(audit)
        db.commit()

    else:
        # Returning user — check active status
        if not user.is_active:
            return RR(url=f"{frontend_url}/login?error=account_deactivated")

    # Issue JWT cookie (same as local login)
    token = create_access_token(data={"sub": str(user.id)})
    redirect_path ="/dashboard"

    redirect_response = RR(url=f"{frontend_url}{redirect_path}")
    redirect_response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=False,
        max_age=28800,
        path="/",
    )

    # Audit log for login
    audit = AuditLog(
        user_id=user.id,
        action="USER_LOGIN",
        detail=f"SSO login for {email}.",
    )
    db.add(audit)
    db.commit()

    return redirect_response

