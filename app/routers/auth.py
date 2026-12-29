from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Customer, Role, User
from app.security import (
    ROLES_PERMISSIONS,
    create_token,
    decode_token,
    get_current_user,
    hash_password,
    log_audit,
    require_permission,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["Auth & RBAC"])
settings = get_settings()


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=4, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=200)
    phone: str = Field("", max_length=40)
    password: str = Field(..., min_length=8, max_length=128)
    whatsapp_opt_in: bool = False


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class StaffCreateRequest(BaseModel):
    email: str
    full_name: str
    phone: str = ""
    password: str = Field(..., min_length=8)
    role_code: str


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "phone": user.phone,
        "role_code": user.role_code,
        "is_active": user.is_active,
        "whatsapp_opt_in": user.whatsapp_opt_in,
        "permissions": ROLES_PERMISSIONS.get(user.role_code, []),
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="An account with this email already exists")
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        phone=payload.phone.strip(),
        password_hash=hash_password(payload.password),
        role_code="customer",
        whatsapp_opt_in=payload.whatsapp_opt_in,
    )
    db.add(user)
    db.flush()
    count = db.query(Customer).count()
    db.add(Customer(
        user_id=user.id,
        customer_code=f"CUST-{count + 1:04d}",
        full_name=user.full_name,
        email=user.email,
        phone=user.phone,
        whatsapp_opt_in=user.whatsapp_opt_in,
    ))
    db.commit()
    access = create_token(str(user.id), user.role_code, "access")
    refresh = create_token(str(user.id), user.role_code, "refresh")
    response.set_cookie("malkh_access_token", access, httponly=True, samesite="lax", secure=settings.APP_ENV == "production")
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "user": _user_dict(user)}


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")
    access = create_token(str(user.id), user.role_code, "access")
    refresh = create_token(str(user.id), user.role_code, "refresh")
    response.set_cookie("malkh_access_token", access, httponly=True, samesite="lax", secure=settings.APP_ENV == "production")
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "user": _user_dict(user)}


@router.post("/refresh")
def refresh_token(payload: RefreshRequest, db: Session = Depends(get_db)):
    data = decode_token(payload.refresh_token)
    if data.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    user = db.query(User).filter(User.id == int(data["sub"]), User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return {
        "access_token": create_token(str(user.id), user.role_code, "access"),
        "token_type": "bearer",
    }


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie("malkh_access_token")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return _user_dict(user)


@router.get("/roles")
def list_roles(db: Session = Depends(get_db), _user=Depends(require_permission("settings:read"))):
    roles = db.query(Role).all()
    return [
        {"code": r.code, "name": r.name, "description": r.description, "permissions": ROLES_PERMISSIONS.get(r.code, [])}
        for r in roles
    ]


@router.get("/users")
def list_users(db: Session = Depends(get_db), _user=Depends(require_permission("users:read"))):
    users = db.query(User).order_by(User.id.asc()).all()
    return [_user_dict(u) for u in users]


@router.post("/users", status_code=201)
def create_staff_user(
    payload: StaffCreateRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("users:write")),
):
    if payload.role_code not in ROLES_PERMISSIONS:
        raise HTTPException(status_code=400, detail="Invalid role code")
    email = payload.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        phone=payload.phone.strip(),
        password_hash=hash_password(payload.password),
        role_code=payload.role_code,
        is_active=True,
    )
    db.add(user)
    db.flush()
    log_audit(db, current_user, "user.created", "user", user.id, {"email": email, "role": payload.role_code})
    db.commit()
    return _user_dict(user)
