"""Authentication endpoints and role-based authorization dependencies.

Authorization is enforced in the backend (not just hidden in the UI):
routes declare a minimum role via `require_role`.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import create_access_token, decode_access_token, verify_password
from app.models.core import RoleName, User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

_ROLE_RANK = {RoleName.VIEWER: 0, RoleName.OPERATOR: 1, RoleName.ADMIN: 2}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: RoleName
    username: str


@router.post("/login", response_model=TokenResponse)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.username == form.username)).scalar_one_or_none()
    if not user or not user.is_active or not verify_password(form.password, user.hashed_password):
        # Log the attempt without echoing credentials.
        logger.warning("failed login attempt", extra={"user": form.username, "action": "login"})
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    logger.info("login", extra={"user": user.username, "action": "login", "resource": "auth"})
    return TokenResponse(
        access_token=create_access_token(user.username, user.role.value),
        role=user.role,
        username=user.username,
    )


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = db.execute(select(User).where(User.username == payload["sub"])).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


def require_role(minimum: RoleName):
    """Dependency factory: allow only users at or above `minimum` role."""

    def checker(user: User = Depends(get_current_user)) -> User:
        if _ROLE_RANK[user.role] < _ROLE_RANK[minimum]:
            raise HTTPException(status_code=403, detail=f"Requires {minimum.value} role or higher")
        return user

    return checker
