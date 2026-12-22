"""JWT auth, bcrypt password hashing, role -> permission map, FastAPI dependencies."""
from __future__ import annotations
import time, secrets
from dataclasses import dataclass
import bcrypt, jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .config import get_settings
from .db import get_engine, query, users

ALL = {"dashboard:read", "fraud:read", "vendor:read", "pipeline:read", "pipeline:run", "workflow:run", "analytics:query", "reports:read", "reports:create",
       "approvals:read", "approvals:decide", "approvals:decide_sensitive", "audit:read", "pii:view", "agents:read", "users:manage"}
ROLES: dict[str, set[str]] = {
    "admin": set(ALL),
    "compliance_officer": ALL - {"users:manage", "pipeline:run"},
    "risk_analyst": {"dashboard:read", "fraud:read", "vendor:read", "pipeline:read", "pipeline:run", "workflow:run", "analytics:query", "reports:read", "reports:create",
                     "approvals:read", "approvals:decide", "agents:read"},
    "auditor": {"dashboard:read", "audit:read", "reports:read", "approvals:read", "agents:read", "pipeline:read"},
    "viewer": {"dashboard:read", "fraud:read", "vendor:read", "pipeline:read", "reports:read", "agents:read"},
}
_bearer = HTTPBearer(auto_error=False)


@dataclass
class User:
    username: str; role: str
    @property
    def perms(self) -> set[str]: return ROLES.get(self.role, set())
    def can(self, p: str) -> bool: return p in self.perms


def hash_pw(pw: str) -> str: return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt(rounds=10)).decode()
def verify_pw(pw: str, h: str) -> bool:
    try: return bcrypt.checkpw(pw.encode()[:72], h.encode())
    except Exception: return False


def make_token(u: User) -> str:
    s = get_settings(); now = int(time.time())
    return jwt.encode({"sub": u.username, "role": u.role, "iat": now, "exp": now + s.jwt_ttl_minutes * 60, "jti": secrets.token_hex(8)}, s.jwt_secret, algorithm=s.jwt_alg)


def decode_token(tok: str) -> User:
    s = get_settings()
    try: d = jwt.decode(tok, s.jwt_secret, algorithms=[s.jwt_alg])
    except jwt.ExpiredSignatureError: raise HTTPException(401, "token expired")
    except jwt.PyJWTError: raise HTTPException(401, "invalid token")
    row = query("SELECT role, active FROM users WHERE username=:u", u=d["sub"])
    if not row or not row[0]["active"]: raise HTTPException(401, "unknown or disabled user")
    return User(d["sub"], row[0]["role"])                      # role re-read from DB: revoking a role takes effect immediately


def current_user(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> User:
    if not cred: raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    u = decode_token(cred.credentials); request.state.user = u; return u


def require(*perms: str):
    def dep(u: User = Depends(current_user)) -> User:
        missing = [p for p in perms if not u.can(p)]
        if missing: raise HTTPException(403, f"missing permission: {', '.join(missing)}")
        return u
    return dep


def seed_users() -> dict[str, str | None]:
    """Creates the demo users. Passwords: AETHER_SEED_PASSWORD, else random (returned ONCE so bootstrap can print them)."""
    s = get_settings(); created = {}
    for name, role in [("admin", "admin"), ("analyst", "risk_analyst"), ("compliance", "compliance_officer"), ("auditor", "auditor"), ("viewer", "viewer")]:
        if query("SELECT 1 FROM users WHERE username=:u", u=name): continue
        pw = s.seed_password or secrets.token_urlsafe(10)
        with get_engine().begin() as c: c.execute(users.insert().values(username=name, password_hash=hash_pw(pw), role=role, active=1))
        created[name] = None if s.seed_password else pw
    return created
