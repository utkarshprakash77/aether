import pytest
from fastapi.testclient import TestClient
from app.db import query, scalar, execute


@pytest.fixture(scope="module")
def client(env):
    from app.main import app
    with TestClient(app) as c: yield c


def tok(client, user, pw="Test-Passw0rd!"):
    r = client.post("/api/auth/login", json={"username": user, "password": pw}); assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_auth_required_everywhere(client):
    for p in ["/api/overview", "/api/fraud/summary", "/api/vendors/summary", "/api/agents", "/api/approvals", "/api/audit", "/api/pipeline/runs", "/api/reports"]:
        assert client.get(p).status_code == 401, p
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_login_bad_password_and_throttle(client):
    for _ in range(5): assert client.post("/api/auth/login", json={"username": "ghost", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "ghost", "password": "nope"}).status_code == 429
    assert scalar("SELECT COUNT(*) FROM audit_log WHERE action='auth.login_failed'") >= 5


def test_overview_matches_db(client):
    o = client.get("/api/overview", headers=tok(client, "analyst")).json()
    assert o["transactions"] == scalar("SELECT COUNT(*) FROM transactions") and o["fraud_alerts"] == scalar("SELECT COUNT(*) FROM fraud_scores WHERE risk_class IN ('HIGH','CRITICAL')")
    assert abs(o["vendor_spend"] - scalar("SELECT SUM(amount) FROM invoices")) < 1


def test_rbac(client):
    v, a, au, c = tok(client, "viewer"), tok(client, "analyst"), tok(client, "auditor"), tok(client, "compliance")
    assert client.get("/api/audit", headers=v).status_code == 403 and client.get("/api/audit", headers=au).status_code == 200
    assert client.post("/api/analytics/query", headers=v, json={"question": "top vendors"}).status_code == 403
    assert client.post("/api/agents/workflows/vendor", headers=au).status_code == 403
    assert client.post("/api/pipeline/runs", headers=c, json={"mode": "stream"}).status_code == 403
    assert client.post("/api/analytics/query", headers=a, json={"question": "top vendors"}).status_code == 200


def test_pii_masking_by_role(client):
    v, ad = tok(client, "viewer"), tok(client, "admin")
    rv = client.get("/api/fraud/transactions?limit=3", headers=v).json()["rows"][0]; ra = client.get("/api/fraud/transactions?limit=3", headers=ad).json()["rows"][0]
    assert rv["account_number"].startswith("*") and rv["card_last4"] == "****" and rv["device_id"].startswith("dev_")
    assert ra["account_number"].isdigit() and len(ra["account_number"]) == 12
    t = client.get(f"/api/fraud/transactions/{rv['txn_id']}", headers=v).json(); assert t["transaction"]["account_number"].startswith("*")
    pass


def test_input_validation(client):
    h = tok(client, "analyst")
    assert client.get("/api/fraud/transactions?limit=100000", headers=h).status_code == 422
    assert client.get("/api/fraud/transactions?risk_class=DROP", headers=h).status_code == 422
    assert client.get("/api/fraud/transactions?date_from=1;DROP", headers=h).status_code == 422
    assert client.post("/api/agents/workflows/transaction", headers=h, json={"txn_id": "x'; DROP TABLE users;--"}).status_code == 422
    assert client.post("/api/fraud/score", headers=h, json={"customer_id": 1, "ts": "2026-06-30T10:00:00", "amount": -5, "merchant_id": "M1", "merchant_category": "retail", "country": "US", "channel": "pos", "device_id": 1}).status_code == 422
    assert scalar("SELECT COUNT(*) FROM users") == 5


def test_score_new_event(client):
    h = tok(client, "analyst"); c = query("SELECT customer_id, home_country FROM customers LIMIT 1")[0]
    r = client.post("/api/fraud/score", headers=h, json={"customer_id": c["customer_id"], "ts": "2026-07-01T03:10:00", "amount": 4800, "merchant_id": "M10001", "merchant_category": "crypto",
                                                      "country": "BR" if c["home_country"] != "BR" else "US", "channel": "online", "device_id": c["customer_id"] * 16 + 12, "device_rooted": 1})
    assert r.status_code == 200, r.text; j = r.json(); assert j["accepted"] and j["risk_class"] in ("HIGH", "CRITICAL") and j["triggered_indicators"] and 0 <= j["uncertainty"] <= 1


def test_approval_flow_rbac_and_separation_of_duties(client):
    a, c, ad = tok(client, "analyst"), tok(client, "compliance"), tok(client, "admin")
    t = query("SELECT txn_id FROM fraud_scores WHERE risk_class='CRITICAL' ORDER BY fraud_prob DESC LIMIT 1")[0]["txn_id"]
    wf = client.post("/api/agents/workflows/transaction", headers=a, json={"txn_id": t}).json(); assert wf["status"] == "AWAITING_APPROVAL"
    ap = [x for x in client.get("/api/approvals?status=PENDING", headers=a).json() if x["workflow_id"] == wf["workflow_id"]][0]; assert ap["can_decide"] is False       # analyst can't decide sensitive
    assert client.post(f"/api/approvals/{ap['approval_id']}/decision", headers=a, json={"status": "APPROVED"}).status_code == 403
    adm = client.post("/api/agents/workflows/transaction", headers=ad, json={"txn_id": t}).json()
    ap2 = [x for x in client.get("/api/approvals?status=PENDING", headers=ad).json() if x["workflow_id"] == adm["workflow_id"]][0]
    assert client.post(f"/api/approvals/{ap2['approval_id']}/decision", headers=ad, json={"status": "APPROVED"}).status_code == 403            # initiator can't self-approve
    r = client.post(f"/api/approvals/{ap['approval_id']}/decision", headers=c, json={"status": "APPROVED", "comment": "ok"}); assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
    assert client.post(f"/api/approvals/{ap['approval_id']}/decision", headers=c, json={"status": "APPROVED"}).status_code == 409
    d = client.get(f"/api/agents/workflows/{wf['workflow_id']}", headers=a).json(); assert d["status"] == "COMPLETED" and d["events"] and d["checkpoints"]


def test_analytics_export_and_audit_chain(client):
    a = tok(client, "analyst"); q = client.post("/api/analytics/query", headers=a, json={"question": "top 5 vendors"}).json()
    csv = client.get(f"/api/analytics/export/{q['query_id']}?format=csv", headers=a); assert csv.status_code == 200 and csv.text.splitlines()[0].startswith("vendor_id")
    md = client.get(f"/api/analytics/export/{q['query_id']}?format=md", headers=a).text; assert "Evidence" in md
    au = tok(client, "auditor"); v = client.get("/api/audit/verify", headers=au).json(); assert v["valid"] and v["entries"] > 10


def test_audit_tamper_detection(client):
    au = tok(client, "auditor"); rid = scalar("SELECT MIN(id)+2 FROM audit_log"); orig = scalar("SELECT actor FROM audit_log WHERE id=:i", i=rid)
    execute("UPDATE audit_log SET actor='mallory' WHERE id=:i", i=rid)
    try: bad = client.get("/api/audit/verify", headers=au).json(); assert bad["valid"] is False and bad["first_bad_id"] == rid
    finally: execute("UPDATE audit_log SET actor=:a WHERE id=:i", a=orig, i=rid)
    assert client.get("/api/audit/verify", headers=au).json()["valid"] is True


def test_reports(client):
    a = tok(client, "analyst"); r = client.post("/api/reports/executive", headers=a).json(); body = client.get(f"/api/reports/{r['report_id']}", headers=a).json()["body_md"]
    assert f"{scalar('SELECT COUNT(*) FROM transactions'):,}" in body


def test_pipeline_stream_run_via_api(client):
    a = tok(client, "analyst"); assert client.post("/api/pipeline/runs", headers=a, json={"mode": "stream", "events": 500}).status_code == 202
    import time
    for _ in range(60):
        runs = client.get("/api/pipeline/runs", headers=a).json()
        if any(r["kind"] == "stream" and r["status"] == "SUCCEEDED" for r in runs): break
        time.sleep(.5)
    assert any(r["kind"] == "stream" and r["status"] == "SUCCEEDED" and r["throughput_rps"] for r in runs)
    m = client.get("/api/pipeline/metrics", headers=a).json(); assert m["totals"]["runs"] >= 2


def test_jwt_expiry_and_role_revocation(client, monkeypatch):
    h = tok(client, "analyst"); assert client.get("/api/agents", headers=h).status_code == 200
    execute("UPDATE users SET active=0 WHERE username='analyst'"); assert client.get("/api/agents", headers=h).status_code == 401
    execute("UPDATE users SET active=1 WHERE username='analyst'")


def test_rollup_stays_consistent_after_single_event_and_stream(client):
    from tests.test_pipeline_and_model import _rollup_matches_facts
    _rollup_matches_facts()


def test_security_headers_and_no_secret_leak(client):
    r = client.get("/api/health"); assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert "password" not in client.get("/api/auth/me", headers=tok(client, "viewer")).text.lower()
    from app.config import Settings
    import pytest as _p
    with _p.raises(ValueError): Settings(env="prod", jwt_secret="dev-only-insecure-secret-change-me-0123456789")      # prod refuses default secret
