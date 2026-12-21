import logging
import pytest
import app as app_module

LOG = "cache.app"


@pytest.fixture
def client(admin_client):
    return admin_client


def test_unknown_path_is_json_404(client):
    res = client.get("/api/nope")
    assert res.status_code == 404 and res.is_json and res.json == {"error": "not found"}


def test_wrong_method_is_json_405_with_allow(client):
    res = client.put("/api/columns", json={})
    assert res.status_code == 405 and res.json == {"error": "method not allowed"}
    assert "GET" in res.headers["Allow"]


def test_oversized_body_is_json_413(client):
    res = client.post("/api/customers", data=b"x" * 1_100_000, content_type="application/json")
    assert res.status_code == 413 and res.json == {"error": "request too large"}


def test_missing_query_param_is_json_400(client):
    res = client.get("/api/routes")
    assert res.status_code == 400 and res.json == {"error": "bad request"}


def test_unexpected_error_is_generic_json_500_and_logged(client, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("secret-detail")
    monkeypatch.setattr(app_module, "query", boom)
    caplog.set_level(logging.INFO, logger=LOG)
    res = client.get("/api/versions")
    assert res.status_code == 500 and res.json == {"error": "internal error"}
    assert "secret-detail" not in res.get_data(as_text=True)
    failure = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert failure and res.headers["X-Request-ID"] in failure[0].getMessage()
    assert failure[0].exc_info is not None


def test_every_response_has_a_fresh_request_id_and_ignores_the_client_one(client):
    a = client.get("/api/columns", headers={"X-Request-ID": "attacker-chosen"})
    b = client.get("/api/columns")
    ids = [a.headers["X-Request-ID"], b.headers["X-Request-ID"]]
    assert all(len(i) == 32 and int(i, 16) >= 0 for i in ids) and ids[0] != ids[1]


def test_request_is_logged_with_method_path_status_and_id_but_no_secrets(client, caplog):
    caplog.set_level(logging.INFO, logger=LOG)
    res = client.post("/api/login", json={"email": "a@example.com", "password": "hunter2-hunter2"})
    line = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO][-1]
    assert f"POST /api/login {res.status_code} {res.headers['X-Request-ID']}" in line
    assert "hunter2" not in caplog.text and "a@example.com" not in caplog.text
