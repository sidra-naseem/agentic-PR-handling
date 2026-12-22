import sqlite3
import pytest
import app as app_module
import auth

T0 = 1_000_000.0
PW = "made-up user passphrase"


@pytest.fixture
def clock(monkeypatch):
    now = [T0]
    monkeypatch.setattr(auth, "clock", lambda: now[0])
    return now


def hit(client, path, ip="10.0.0.1", body=None):
    return client.post(path, json=body or {"email": "x@example.com", "password": PW, "token": "t"},
                       environ_overrides={"REMOTE_ADDR": ip})


@pytest.mark.parametrize("path", ["/api/signup", "/api/reset"])
def test_public_posts_are_limited_per_ip_with_retry_after(client, clock, path):
    for _ in range(auth.PUBLIC_LIMIT):
        assert hit(client, path).status_code != 429
    r = hit(client, path)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) == auth.PUBLIC_WINDOW
    assert r.get_json() == {"error": "too many requests, try again later"}


def test_the_limit_is_per_ip_and_per_endpoint(client, clock):
    for _ in range(auth.PUBLIC_LIMIT):
        hit(client, "/api/signup")
    assert hit(client, "/api/signup", ip="10.0.0.2").status_code != 429
    assert hit(client, "/api/reset").status_code != 429


def test_the_limit_lifts_after_the_window(client, clock):
    for _ in range(auth.PUBLIC_LIMIT + 1):
        hit(client, "/api/signup")
    clock[0] += auth.PUBLIC_WINDOW + 1
    assert hit(client, "/api/signup").status_code != 429


def test_a_blocked_request_is_audited_and_does_not_reach_the_handler(client, clock):
    for _ in range(auth.PUBLIC_LIMIT):
        hit(client, "/api/signup")
    hit(client, "/api/signup")
    con = sqlite3.connect(app_module.DB_PATH)
    assert con.execute("SELECT COUNT(*) FROM AuthEvents WHERE Event='signup' AND Outcome='rate_limited'").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM AuthEvents WHERE Event='signup'").fetchone()[0] == auth.PUBLIC_LIMIT + 1


def test_writes_are_limited_per_user_and_reads_are_not(admin_client, clock):
    row = {"name": "n"}
    for i in range(auth.WRITE_LIMIT):
        assert admin_client.post("/api/customers", json={"name": f"c{i}"}).status_code == 200
    r = admin_client.post("/api/customers", json=row)
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert admin_client.get("/api/customers").status_code == 200


def test_one_users_writes_do_not_use_up_anothers(admin_client, clock):
    for i in range(auth.WRITE_LIMIT):
        admin_client.post("/api/customers", json={"name": f"c{i}"})
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    other = app_module.app.test_client()
    other.environ_base["HTTP_ORIGIN"] = "http://localhost"
    assert other.post("/api/login", json={"email": "ann@example.com", "password": PW}).status_code == 200
    assert other.post("/api/routes/bulk_delete", json={"ids": []}).status_code != 429


def test_a_failing_limiter_does_not_break_the_request(admin_client, clock, monkeypatch):
    monkeypatch.setattr(auth, "rate_wait", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    assert admin_client.post("/api/customers", json={"name": "ok"}).status_code == 200


def test_rate_hits_table_is_part_of_the_migrated_schema():
    con = sqlite3.connect(":memory:")
    auth.migrate(con)
    assert [r[1] for r in con.execute("PRAGMA table_info(RateHits)")] == ["Key", "At"]


def test_old_hits_are_pruned(client, clock):
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("INSERT INTO RateHits(Key, At) VALUES ('old', ?)", (T0 - 7200,))
    con.commit()
    auth.rate_wait(con, "k", 5, 60)
    assert con.execute("SELECT COUNT(*) FROM RateHits WHERE Key='old'").fetchone()[0] == 0
