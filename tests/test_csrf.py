import pytest
import app as app_module
from conftest import ADMIN_PW

SAME = {"Origin": "http://localhost"}


@pytest.mark.parametrize("method", ["post", "put", "delete"])
@pytest.mark.parametrize("origin", ["http://evil.example", "null", "https://localhost"])
def test_foreign_origin_rejected(client, method, origin):
    r = getattr(client, method)("/api/login", headers={"Origin": origin})
    assert r.status_code == 403
    assert r.get_json() == {"error": "cross-origin request refused"}


def test_same_origin_allowed(client):
    r = client.post("/api/login", json={}, headers=SAME)
    assert r.status_code != 403


def test_no_origin_allowed_without_a_session_cookie(client):
    assert client.post("/api/login", json={}).status_code != 403


def test_no_origin_refused_when_a_session_cookie_is_sent(admin_client):
    raw = app_module.app.test_client()
    raw.post("/api/login", json={"email": "admin@example.com", "password": ADMIN_PW})
    assert raw.get("/api/me").status_code == 200
    for call in (raw.post, raw.put, raw.delete):
        r = call("/api/customers/1", json={"name": "Hijacked"})
        assert r.status_code == 403 and r.get_json() == {"error": "origin header required"}
    assert raw.post("/api/customers", json={"name": "Fine"}, headers=SAME).status_code == 200


def test_get_ignores_origin(client):
    r = client.get("/api/me", headers={"Origin": "http://evil.example"})
    assert r.status_code != 403
