import datetime, sqlite3
import pytest
import app as app_module
import auth

PW = "a made-up passphrase"


@pytest.fixture
def users(client):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 2)
    auth.make_admin(app_module.DB_PATH, "boss@example.com", PW)


def login(client, email="ann@example.com", password=PW):
    return client.post("/api/login", json={"email": email, "password": password})


def test_good_login_returns_the_user_and_never_the_password_or_hash(client, users):
    r = login(client)
    assert r.status_code == 200
    assert r.get_json() == {"email": "ann@example.com", "isAdmin": False, "customerId": 2}
    text = r.get_data(as_text=True)
    assert PW not in text and "scrypt" not in text


def test_me_needs_a_session_then_returns_the_user(client, users):
    assert client.get("/api/me").status_code == 401
    login(client, "ANN@example.com")
    assert client.get("/api/me").get_json()["customerId"] == 2


def test_admin_has_no_customer(client, users):
    assert login(client, "boss@example.com").get_json() == {"email": "boss@example.com", "isAdmin": True, "customerId": None}


def test_wrong_password_and_unknown_email_look_identical(client, users):
    a, b = login(client, password="wrong passphrase!"), login(client, "nobody@example.com")
    assert a.status_code == b.status_code == 401
    assert a.get_data() == b.get_data() and b"invalid email or password" in a.get_data()
    assert client.get("/api/me").status_code == 401


def test_unknown_email_still_costs_a_password_check(client, users, monkeypatch):
    calls = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda h, p: calls.append(1) or real(h, p))
    login(client, "nobody@example.com")
    assert len(calls) == 1


@pytest.mark.parametrize("email", ["' OR '1'='1", "ann@example.com' --", "x'); DROP TABLE Users;--"])
def test_sql_in_the_email_is_just_a_failed_login(client, users, email):
    assert login(client, email, "' OR '1'='1' --").status_code == 401
    assert sqlite3.connect(app_module.DB_PATH).execute("SELECT COUNT(*) FROM Users").fetchone()[0] == 2


@pytest.mark.parametrize("pw", [None, 123456789012, "", "x" * 5000, ["a"]])
def test_odd_passwords_are_a_failed_login(client, users, pw):
    assert login(client, password=pw).status_code == 401


@pytest.mark.parametrize("kw", [{"data": "email=a&password=b"}, {"json": [1]}, {"data": "nope"}])
def test_login_body_must_be_a_json_object(client, users, kw):
    assert client.post("/api/login", **kw).status_code == 400


def test_logout_ends_the_session(client, users):
    login(client)
    assert client.post("/api/logout", json={}).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_logout_refuses_a_plain_form_post(client, users):
    login(client)
    assert client.post("/api/logout", data="x=1").status_code == 415
    assert client.get("/api/me").status_code == 200


def test_session_cookie_is_httponly_and_samesite_lax(client, users):
    cookie = login(client).headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "session=" in cookie


def test_cookie_is_secure_only_when_asked():
    assert auth.cookie_secure({"COOKIE_SECURE": "1"}) is True
    assert auth.cookie_secure({}) is False and auth.cookie_secure({"COOKIE_SECURE": "0"}) is False
    assert app_module.app.config["SESSION_COOKIE_HTTPONLY"] is True


def test_session_lasts_8_hours_and_then_expires(client, users, monkeypatch):
    assert app_module.app.config["PERMANENT_SESSION_LIFETIME"] == datetime.timedelta(hours=8)
    login(client)
    monkeypatch.setitem(app_module.app.config, "PERMANENT_SESSION_LIFETIME", datetime.timedelta(seconds=-1))
    assert client.get("/api/me").status_code == 401


def test_cookie_of_a_deleted_user_stops_working(client, users):
    login(client)
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("DELETE FROM Users WHERE Email='ann@example.com'")
    con.commit()
    assert client.get("/api/me").status_code == 401


def test_logging_in_as_someone_else_replaces_the_session(client, users):
    login(client)
    login(client, "boss@example.com")
    assert client.get("/api/me").get_json()["email"] == "boss@example.com"
