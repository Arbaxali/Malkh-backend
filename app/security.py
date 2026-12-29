import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db

settings = get_settings()
bearer_scheme = HTTPBearer(auto_error=False)

# Role definitions & granular permissions matrix
ROLES_PERMISSIONS: dict[str, list[str]] = {
    "super_admin": ["*"],
    "business_owner": ["*"],
    "sales_manager": [
        "dashboard:read", "crm:read", "crm:write", "crm:delete", "crm:export",
        "orders:read", "customers:read", "customers:write",
        "whatsapp:read", "whatsapp:write", "invoices:read", "analytics:read",
    ],
    "crm_executive": [
        "dashboard:read", "crm:read", "crm:write", "customers:read",
        "whatsapp:read", "whatsapp:write", "orders:read",
    ],
    "accountant": [
        "dashboard:read", "invoices:read", "invoices:write", "invoices:cancel",
        "orders:read", "payments:read", "payments:write", "purchases:read",
        "analytics:read", "customers:read",
    ],
    "inventory_manager": [
        "dashboard:read", "inventory:read", "inventory:write",
        "suppliers:read", "suppliers:write", "purchases:read", "purchases:write",
        "batches:read", "batches:write", "orders:read", "products:read",
    ],
    "packing_ops_manager": [
        "dashboard:read", "batches:read", "batches:write",
        "inventory:read", "inventory:write", "suppliers:read",
        "orders:read", "orders:write",
    ],
    "customer_support": [
        "dashboard:read", "support:read", "support:write",
        "orders:read", "customers:read", "whatsapp:read", "whatsapp:write",
    ],
    "warehouse_staff": [
        "dashboard:read", "inventory:read", "inventory:write",
        "orders:read", "orders:pack", "batches:read",
    ],
    "customer": [
        "account:self", "orders:self", "support:self", "wishlist:self",
    ],
}


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash or "$" not in password_hash:
        return False
    parts = password_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return hmac.compare_digest(dk.hex(), expected_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_token(subject: str, role: str, token_type: str = "access", expires_seconds: int | None = None) -> str:
    if expires_seconds is None:
        expires_seconds = (
            settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
            if token_type == "access"
            else settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
        )
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url_encode(json.dumps({
        "sub": subject,
        "role": role,
        "type": token_type,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_seconds,
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(settings.SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_token(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token format")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(settings.SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature")
    payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    if payload.get("exp", 0) < int(time.time()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
    return payload


def has_permission(role: str, permission: str) -> bool:
    perms = ROLES_PERMISSIONS.get(role, [])
    if "*" in perms:
        return True
    if permission in perms:
        return True
    prefix = permission.split(":")[0]
    return f"{prefix}:*" in perms


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    from app.models import User

    token = None
    if creds and creds.credentials:
        token = creds.credentials
    elif "malkh_access_token" in request.cookies:
        token = request.cookies["malkh_access_token"]
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")
    user = db.query(User).filter(User.id == int(payload["sub"]), User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return user


def get_optional_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    try:
        return get_current_user(request, creds, db)
    except HTTPException:
        return None


def require_permission(permission: str):
    def checker(user=Depends(get_current_user)):
        if not has_permission(user.role_code, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: requires {permission}",
            )
        return user
    return checker


def require_staff(user=Depends(get_current_user)):
    if user.role_code == "customer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Staff access required")
    return user


def log_audit(db: Session, user, action: str, entity_type: str, entity_id: str | int | None = None, details: dict | None = None):
    from app.models import AuditLog
    entry = AuditLog(
        user_id=user.id if user else None,
        user_email=user.email if user else "system",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        details_json=json.dumps(details or {}, default=str),
    )
    db.add(entry)
