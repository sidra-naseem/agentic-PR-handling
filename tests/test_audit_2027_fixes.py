"""Fixes for the 2027-01-01 break-it audit (docs/audit-2027-01-01.md): each test replays an attack that worked."""
import sqlite3
import pytest
import app as app_module
import auth
from tests.conftest import ADMIN_PW

USER_PW = "made-up user passphrase"


def route(**extra):
    body = {c: "x" if c in app_module.STR_COLS else 1 for c in app_module.COLS}
    return {**body, "CustomerID": 1, "SourceSet": "V1", **extra}


def new_client():
    c = app_module.app.test_client()
    c.environ_base["HTTP_ORIGIN"] = "http://localhost"
    return c


def copy_session(src):
    c = new_client()
    c.set_cookie("session", src.get_cookie("session").value)
    return c


def test_a_copied_session_stops_working_after_logout(admin_client):
    stolen = copy_session(admin_client)
    assert stolen.get("/api/customers").status_code == 200
    assert admin_client.post("/api/logout", json={}).status_code == 200
    assert stolen.get("/api/customers").status_code == 401


def test_logging_in_again_right_after_logout_works_even_in_the_same_millisecond(admin_client, monkeypatch):
    monkeypatch.setattr(auth, "clock", lambda: 1_000_000.0)
    admin_client.post("/api/logout", json={})
    c = new_client()
    assert c.post("/api/login", json={"email": "admin@example.com", "password": ADMIN_PW}).status_code == 200
    assert c.get("/api/customers").status_code == 200


def test_a_password_reset_ends_existing_sessions(admin_client):
    stolen = copy_session(admin_client)
    token = auth.issue_reset(app_module.DB_PATH, "admin@example.com")
    r = new_client().post("/api/reset", json={"email": "admin@example.com", "token": token, "password": "a new made-up passphrase"})
    assert r.status_code == 200
    assert stolen.get("/api/customers").status_code == 401


def test_an_admin_set_password_ends_existing_sessions(admin_client):
    stolen = copy_session(admin_client)
    auth.set_password(app_module.DB_PATH, "admin@example.com", "another made-up passphrase")
    assert stolen.get("/api/customers").status_code == 401


def test_a_session_without_an_issue_time_is_refused_once_the_user_has_revoked(admin_client):
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("UPDATE Users SET SessionsRevokedAt=5")
    con.commit()
    with admin_client.session_transaction() as s:
        s.pop("iat", None)
    assert admin_client.get("/api/customers").status_code == 401


@pytest.mark.parametrize("field", ["Origin", "Airlines", "GdsIds"])
def test_route_text_over_the_limit_is_refused_on_add_and_update(admin_client, field):
    long = route(**{field: "L" * (app_module.MAX_TEXT + 1)})
    assert admin_client.post("/api/routes", json=long).status_code == 400
    assert admin_client.put("/api/routes/1", json=long).status_code == 400
    assert admin_client.post("/api/routes", json=route(**{field: "L" * app_module.MAX_TEXT})).status_code == 200


def test_a_route_for_a_customer_that_does_not_exist_is_refused(admin_client):
    before = sqlite3.connect(app_module.DB_PATH).execute("SELECT COUNT(*) FROM Routes").fetchone()[0]
    for cid in (999, [1], "x"):
        r = admin_client.post("/api/routes", json=route(CustomerID=cid))
        assert r.status_code == 404 and r.get_json() == {"error": "customer not found"}, cid
    assert sqlite3.connect(app_module.DB_PATH).execute("SELECT COUNT(*) FROM Routes").fetchone()[0] == before


def test_a_customer_at_the_route_limit_gets_409(admin_client, monkeypatch):
    n = sqlite3.connect(app_module.DB_PATH).execute("SELECT COUNT(*) FROM Routes WHERE CustomerID=1").fetchone()[0]
    assert n > 0
    monkeypatch.setattr(app_module, "MAX_ROUTES_PER_CUSTOMER", n)
    r = admin_client.post("/api/routes", json=route())
    assert r.status_code == 409 and "route limit" in r.get_json()["error"]


def test_migration_4_indexes_the_limiter_and_audit_tables(client):
    con = sqlite3.connect(app_module.DB_PATH)
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_ratehits_key_at", "ix_loginfailures_key_at", "ix_authevents_at"} <= names
    plan = " ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN SELECT At FROM RateHits WHERE Key=? AND At>? ORDER BY At", ("k", 0)))
    assert "ix_ratehits_key_at" in plan and "SCAN RateHits" not in plan


def test_the_ui_encodes_customer_and_version_in_every_query_string():
    import os, re
    js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "app.js"), encoding="utf-8").read()
    params = re.findall(r"(customer_id|version)=\$\{([^}]*)\}", js)
    assert params and all(expr.startswith("encodeURIComponent(") for _, expr in params)
