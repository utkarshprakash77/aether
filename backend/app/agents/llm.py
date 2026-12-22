"""Optional, configurable LLM access. Returns None when disabled/unavailable so every caller has a deterministic fallback.
The LLM is only ever used to (a) phrase narratives from structured facts and (b) propose a *plan* that is re-validated by Pydantic."""
from __future__ import annotations
import json, logging
import httpx
from ..config import get_settings

log = logging.getLogger("aether.llm")


def enabled() -> bool:
    s = get_settings(); return s.llm_provider != "none" and bool(s.llm_api_key)


def complete(system: str, user: str, max_tokens: int = 600, timeout: float = 20.0) -> str | None:
    s = get_settings()
    if not enabled(): return None
    try:
        if s.llm_provider == "anthropic":
            r = httpx.post((s.llm_base_url or "https://api.anthropic.com") + "/v1/messages", timeout=timeout,
                           headers={"x-api-key": s.llm_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                           json={"model": s.llm_model, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": user}]})
            r.raise_for_status(); return "".join(b.get("text", "") for b in r.json()["content"]).strip()
        r = httpx.post((s.llm_base_url or "https://api.openai.com/v1") + "/chat/completions", timeout=timeout, headers={"Authorization": f"Bearer {s.llm_api_key}"},
                       json={"model": s.llm_model, "max_tokens": max_tokens, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status(); return r.json()["choices"][0]["message"]["content"].strip()
    except Exception as e:
        log.warning("LLM call failed, using deterministic fallback: %s", e); return None


def complete_json(system: str, user: str) -> dict | None:
    t = complete(system, user)
    if not t: return None
    try: return json.loads(t[t.index("{"): t.rindex("}") + 1])
    except Exception: return None
