"""Field-level masking. Users without `pii:view` never receive full account numbers / device ids."""
from __future__ import annotations
import hashlib
from .security import User

def mask_account(a: str | None) -> str | None: return None if not a else "*" * max(len(a) - 4, 0) + a[-4:]
def mask_card(c: str | None) -> str | None: return None if not c else "**** **** **** " + c[-4:]
def mask_device(d) -> str | None: return None if d is None else "dev_" + hashlib.sha256(str(d).encode()).hexdigest()[:8]

def mask_row(r: dict, user: User) -> dict:
    if user.can("pii:view"): return r
    r = dict(r)
    if "account_number" in r: r["account_number"] = mask_account(r["account_number"])
    if "card_last4" in r: r["card_last4"] = "****"
    if "device_id" in r: r["device_id"] = mask_device(r["device_id"])
    return r

def mask_rows(rows: list[dict], user: User) -> list[dict]: return [mask_row(r, user) for r in rows]
