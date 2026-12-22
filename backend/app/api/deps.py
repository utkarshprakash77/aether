from __future__ import annotations
from fastapi import Request
from .. import audit
from ..security import User

def audit_user(u: User, action: str, resource: str = "", detail: dict | None = None, request: Request | None = None):
    d = dict(detail or {}); 
    if request is not None and request.client: d["ip"] = request.client.host
    audit.log(u.username, u.role, action, resource, d)
