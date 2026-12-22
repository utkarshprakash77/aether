import time
from collections import defaultdict
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from .. import audit
from ..db import query
from ..security import User, make_token, verify_pw, current_user
from fastapi import Depends

router = APIRouter(prefix="/api/auth", tags=["auth"])
_fails: dict[str, list[float]] = defaultdict(list)


class Login(BaseModel): username: str = Field(min_length=1, max_length=64); password: str = Field(min_length=1, max_length=128)


@router.post("/login")
def login(body: Login, request: Request):
    key = f"{request.client.host if request.client else '?'}:{body.username}"; now = time.time()
    _fails[key] = [t for t in _fails[key] if now - t < 60]
    if len(_fails[key]) >= 5: raise HTTPException(429, "too many failed attempts; retry in a minute")
    r = query("SELECT username, password_hash, role, active FROM users WHERE username=:u", u=body.username)
    if not r or not r[0]["active"] or not verify_pw(body.password, r[0]["password_hash"]):
        _fails[key].append(now); audit.log(body.username[:64], None, "auth.login_failed", "", {"ip": request.client.host if request.client else None})
        raise HTTPException(401, "invalid credentials")
    u = User(r[0]["username"], r[0]["role"]); audit.log(u.username, u.role, "auth.login", "", {}); return {"access_token": make_token(u), "token_type": "bearer", "role": u.role, "username": u.username}


@router.get("/me")
def me(u: User = Depends(current_user)): return {"username": u.username, "role": u.role, "permissions": sorted(u.perms)}
