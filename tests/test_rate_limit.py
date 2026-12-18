import importlib.util, os, sqlite3
import pytest
import app as app_module
import auth

PW = "made-up user passphrase"
T0 = 1_000_000.0


@pytest.fixture
def clock(monkeypatch):
    now = [T0]
    monkeypatch.setattr(auth, "clock", lambda: now[0])
    return now


@pytest.fixture
def users(client, clock):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    auth.add_user(app_module.DB_PATH, "bob@example.com", PW, 2)


def attempt(email="ann@example.com", password="wrong passphrase!", ip="10.0.0.1", client=None):
    c = client or app_module.app.test_client()
    return c.post("/api/login", json={"email": email, "password": password}, environ_overrides={"REMOTE_ADDR": ip})


def fail(n, **kw):
    for _ in range(n):
        assert attempt(**kw).status_code == 401


def test_five_failures_then_429_even_with_the_right_password(users):
    fail(5)
    r = attempt(password=PW)
    assert r.status_code == 429 and "too many" in r.get_json()["error"]
    assert 0 < int(r.headers["Retry-After"]) <= auth.WINDOW


def test_the_block_ends_after_the_window(users, clock):
    fail(5)
    clock[0] += auth.WINDOW + 1
    assert attempt(password=PW).status_code == 200


def test_blocked_attempts_do_not_extend_the_block(users, clock):
    fail(5)
    clock[0] += 100
    assert attempt().status_code == 429
    clock[0] += auth.WINDOW - 99
    assert attempt(password=PW).status_code == 200


def test_the_limit_is_per_email_so_another_ip_cannot_get_past_it(users):
    fail(5, ip="10.0.0.1")
    assert attempt(ip="10.0.0.2", password=PW).status_code == 429


def test_the_limit_is_per_ip_across_different_emails(users):
    for i in range(5):
        assert attempt(email=f"ghost{i}@example.com", ip="10.0.0.9").status_code == 401
    assert attempt(email="ann@example.com", password=PW, ip="10.0.0.9").status_code == 429
    assert attempt(email="ann@example.com", password=PW, ip="10.0.0.8").status_code == 200


def test_other_users_are_not_locked_out_by_someone_elses_failures(users):
    fail(5, email="ann@example.com", ip="10.0.0.1")
    assert attempt(email="bob@example.com", password=PW, ip="10.0.0.2").status_code == 200


def test_email_counter_ignores_case(users):
    fail(3, email="ANN@example.com")
    fail(2, email="ann@Example.com", ip="10.0.0.2")
    assert attempt(password=PW, ip="10.0.0.3").status_code == 429


def test_success_resets_only_that_users_email_counter(users):
    fail(4, email="ann@example.com", ip="10.0.0.1")
    fail(4, email="bob@example.com", ip="10.0.0.2")
    assert attempt(email="ann@example.com", password=PW, ip="10.0.0.3").status_code == 200
    fail(4, email="ann@example.com", ip="10.0.0.4")
    assert attempt(email="ann@example.com", password=PW, ip="10.0.0.5").status_code == 200
    assert attempt(email="bob@example.com", ip="10.0.0.6").status_code == 401
    assert attempt(email="bob@example.com", password=PW, ip="10.0.0.7").status_code == 429


def test_success_does_not_reset_the_ip_counter(users):
    fail(4, ip="10.0.0.1", email="ghost@example.com")
    assert attempt(email="bob@example.com", password=PW, ip="10.0.0.1").status_code == 200
    assert attempt(email="ghost2@example.com", ip="10.0.0.1").status_code == 401
    assert attempt(email="bob@example.com", password=PW, ip="10.0.0.1").status_code == 429


def test_old_failures_are_forgotten_and_pruned(users, clock):
    fail(4)
    clock[0] += auth.WINDOW + 1
    fail(4)
    assert attempt(password=PW).status_code == 200
    con = sqlite3.connect(app_module.DB_PATH)
    assert con.execute("SELECT COUNT(*) FROM LoginFailures WHERE At < ?", (clock[0] - auth.WINDOW,)).fetchone()[0] == 0


def test_only_email_and_ip_are_stored_never_the_password(users):
    attempt(email="x'); DROP TABLE Users;--", password="a secret guess 123")
    con = sqlite3.connect(app_module.DB_PATH)
    dump = str(con.execute("SELECT * FROM LoginFailures").fetchall())
    assert "secret" not in dump and "email:" in dump and "ip:10.0.0.1" in dump
    assert con.execute("SELECT COUNT(*) FROM Users").fetchone()[0] == 2


def test_unlock_script_clears_a_locked_email(users):
    fail(5)
    spec = importlib.util.spec_from_file_location("user_script", os.path.join(os.path.dirname(__file__), "..", "scripts", "user.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["unlock", "ANN@example.com"]) is None
    assert attempt(password=PW, ip="10.0.0.2").status_code == 200
    assert mod.main(["unlock"]) == mod.__doc__
