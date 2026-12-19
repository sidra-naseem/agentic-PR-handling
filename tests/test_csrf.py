import pytest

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


def test_no_origin_allowed(client):
    assert client.post("/api/login", json={}).status_code != 403


def test_get_ignores_origin(client):
    r = client.get("/api/me", headers={"Origin": "http://evil.example"})
    assert r.status_code != 403
