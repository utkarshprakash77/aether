from __future__ import annotations
from .db import get_engine, jdump, reports, utcnow
from .reporting import builders
from .vendor import engine as V


def create_report(kind: str, user: str) -> int:
    if kind == "executive": title, body = builders.executive_summary()
    else:
        vend = {"summary": {"summary": V.summary(), "top": V.top_vendors(10), "categories": V.category_spend()}, "concentration": V.concentration(), "anomalies": {"invoice_outliers": V.invoice_outliers()[:10]},
                "duplicates": V.duplicates(), "inefficiencies": V.inefficiencies()}
        title, body = builders.vendor_review({"workflow_id": "adhoc", "vendor": vend, "decision": {}, "approval": {}}); title = "Vendor expenditure report"
    with get_engine().begin() as c:
        return int(c.execute(reports.insert().values(kind=kind, title=title, body_md=body, params="{}", created_by=user, created_at=utcnow())).inserted_primary_key[0])
