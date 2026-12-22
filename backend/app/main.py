from __future__ import annotations
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from . import audit
from .api import auth, dashboard, ops
from .cache import cache
from .config import get_settings
from .db import init_db, query
from .ml.scorer import get_scorer
from .security import seed_users

log = logging.getLogger("aether")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings(); init_db()
    if s.env != "dev" and not s.seed_password and not query("SELECT 1 FROM users LIMIT 1"):
        raise RuntimeError("AETHER_SEED_PASSWORD must be set to create the initial users when AETHER_ENV != dev")
    for u, pw in seed_users().items():
        if pw: log.warning("created dev user %s with generated password %s (shown once)", u, pw)
    yield


app = FastAPI(title="AETHER – Enterprise AI Intelligence & Risk Platform", version="1.0.0", lifespan=lifespan,
              description="Synthetic-data BFSI platform: fraud scoring, vendor spend intelligence, LangGraph agents, NL analytics. All endpoints except /api/health and /api/auth/login require a JWT.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"], allow_credentials=False)


@app.middleware("http")
async def audit_mutations(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'none'"})
    u = getattr(request.state, "user", None)
    if resp.status_code in (401, 403) and not request.url.path.endswith("/login"):
        audit.log(u.username if u else "anonymous", u.role if u else None, "access.denied", f"{request.method} {request.url.path}", {"status": resp.status_code})
    elif request.method not in ("GET", "HEAD", "OPTIONS") and u and resp.status_code < 400 and not request.url.path.endswith("/login"):
        audit.log(u.username, u.role, "api.mutation", f"{request.method} {request.url.path}", {"status": resp.status_code})
    return resp


app.include_router(auth.router); app.include_router(dashboard.router); app.include_router(ops.router)


@app.get("/api/health", tags=["system"])
def health():
    from .agents import llm
    s = get_settings(); sc = get_scorer()
    return {"status": "ok", "db": s.database_url.split(":")[0], "model": sc.version if sc else None, "cache": cache.backend, "kafka": "configured" if s.kafka_bootstrap else "in-memory bus",
            "llm": s.llm_provider if llm.enabled() else "disabled (deterministic planner/narrator)"}
