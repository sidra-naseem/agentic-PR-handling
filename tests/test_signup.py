import sqlite3
import pytest
import app as app_module
import auth

PW = "a made-up passphrase"


def rows(sql, args=()):
    con = sqlite3.connect(app_module.DB_PATH)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute(sql, args)]


def invite(email="ann@example.com", customer=2):
    auth.add_invite(app_module.DB_PATH, email, customer)


def signup(client, **body):
    return client.post("/api/signup", json={"email": "ann@example.com", "password": PW} | body)


def test_invited_signup_creates_a_user_linked_to_the_customer(client):
    invite()
    r = signup(client)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    (u,) = rows("SELECT * FROM Users")
    assert u["Email"] == "ann@example.com" and u["CustomerID"] == 2 and u["IsAdmin"] == 0


def test_password_is_stored_as_a_hash_and_never_returned(client):
    invite()
    r = signup(client)
    (u,) = rows("SELECT * FROM Users")
    assert PW not in u["PasswordHash"] and auth.verify_password(u["PasswordHash"], PW)
    assert PW not in r.get_data(as_text=True) and u["PasswordHash"] not in r.get_data(as_text=True)


def test_invite_is_single_use(client):
    invite()
    signup(client)
    assert rows("SELECT * FROM Invites") == []
    assert signup(client).status_code == 409


def test_email_not_invited_is_403(client):
    r = signup(client)
    assert r.status_code == 403 and "error" in r.get_json()
    assert rows("SELECT * FROM Users") == []


def test_invite_matches_ignoring_case(client):
    invite("Ann@Example.com")
    assert signup(client, email="ANN@example.COM").status_code == 200


def test_duplicate_email_in_any_case_is_409_and_keeps_the_admin(client):
    auth.make_admin(app_module.DB_PATH, "Owner@example.com", PW)
    invite("owner@example.com")
    r = signup(client, email="owner@example.com", password="another passphrase")
    assert r.status_code == 409
    (u,) = rows("SELECT * FROM Users")
    assert u["IsAdmin"] == 1 and auth.verify_password(u["PasswordHash"], PW)


@pytest.mark.parametrize("body", [{"password": "short"}, {"password": "x" * 129}, {"password": 123456789012},
                                  {"email": "not-an-email"}, {"email": None}, {"email": "x'); DROP TABLE Users;--@a.com"}])
def test_invalid_input_is_400(client, body):
    invite()
    assert signup(client, **body).status_code == 400
    assert rows("SELECT * FROM Users") == []


@pytest.mark.parametrize("kw", [{"data": "email=ann@example.com&password=x"}, {"json": [1, 2]}, {"data": "not json"}])
def test_body_must_be_a_json_object(client, kw):
    invite()
    r = client.post("/api/signup", **kw)
    assert r.status_code == 400 and "error" in r.get_json()


def test_signup_cannot_set_admin_or_customer(client):
    invite()
    signup(client, IsAdmin=1, isAdmin=True, CustomerID=1, customer_id=1)
    (u,) = rows("SELECT * FROM Users")
    assert u["IsAdmin"] == 0 and u["CustomerID"] == 2


def test_oversized_body_is_413(client):
    r = client.post("/api/signup", data=b"{" + b" " * 3_000_000 + b"}", content_type="application/json")
    assert r.status_code == 413


def test_add_invite_rejects_unknown_customer_bad_email_and_duplicate(client):
    with pytest.raises(auth.AuthError, match="customer"):
        auth.add_invite(app_module.DB_PATH, "a@x.com", 999)
    with pytest.raises(auth.AuthError):
        auth.add_invite(app_module.DB_PATH, "nope", 1)
    invite("a@x.com", 1)
    with pytest.raises(auth.AuthError, match="invite"):
        auth.add_invite(app_module.DB_PATH, "A@X.com", 2)


def test_migrate_adds_customer_id_to_an_older_users_table(tmp_path):
    p = str(tmp_path / "old.db")
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE Users (UserID INTEGER PRIMARY KEY AUTOINCREMENT, Email TEXT NOT NULL UNIQUE COLLATE NOCASE,"
                " PasswordHash TEXT NOT NULL, CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, IsAdmin INTEGER NOT NULL DEFAULT 0)")
    con.execute("INSERT INTO Users(Email, PasswordHash, IsAdmin) VALUES ('o@x.com', 'h', 1)")
    auth.migrate(con)
    row = con.execute("SELECT Email, IsAdmin, CustomerID FROM Users").fetchone()
    assert row == ("o@x.com", 1, None)
    auth.migrate(con)  # safe to run twice


def test_invite_script_creates_an_invite_and_reports_errors(client, capsys):
    import importlib.util, os
    spec = importlib.util.spec_from_file_location("invite_script", os.path.join(os.path.dirname(__file__), "..", "scripts", "invite.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["bob@example.com", "1"]) is None
    assert rows("SELECT Email, CustomerID FROM Invites") == [{"Email": "bob@example.com", "CustomerID": 1}]
    assert "not invited" in mod.main(["bob@example.com", "1"])
    assert mod.main(["only-one-arg"]) == mod.__doc__ and mod.main(["a@x.com", "abc"]) == mod.__doc__
