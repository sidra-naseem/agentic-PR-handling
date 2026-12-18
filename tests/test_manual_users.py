import importlib.util, os, sqlite3
import pytest
import app as app_module
import auth

PW, NEW = "a made-up passphrase", "another made-up passphrase"


def script():
    spec = importlib.util.spec_from_file_location("user_script", os.path.join(os.path.dirname(__file__), "..", "scripts", "user.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def users():
    con = sqlite3.connect(app_module.DB_PATH)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("SELECT * FROM Users")]


def test_add_user_links_the_customer_and_stores_a_hash(client):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 2)
    (u,) = users()
    assert u["CustomerID"] == 2 and u["IsAdmin"] == 0
    assert PW not in u["PasswordHash"] and auth.verify_password(u["PasswordHash"], PW)


def test_add_user_rejects_unknown_customer_weak_password_and_duplicate(client):
    with pytest.raises(auth.AuthError, match="customer"):
        auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 999)
    with pytest.raises(auth.AuthError):
        auth.add_user(app_module.DB_PATH, "ann@example.com", "short", 1)
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    with pytest.raises(auth.Duplicate):
        auth.add_user(app_module.DB_PATH, "ANN@example.com", PW, 2)
    assert len(users()) == 1


def test_set_password_changes_only_that_user_and_drops_reset_tokens(client):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    auth.add_user(app_module.DB_PATH, "bob@example.com", PW, 2)
    auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    auth.set_password(app_module.DB_PATH, "ANN@example.com", NEW)
    ann, bob = users()
    assert auth.verify_password(ann["PasswordHash"], NEW) and auth.verify_password(bob["PasswordHash"], PW)
    con = sqlite3.connect(app_module.DB_PATH)
    assert con.execute("SELECT COUNT(*) FROM ResetTokens").fetchone()[0] == 0


def test_set_password_refuses_unknown_user_and_weak_password(client):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    with pytest.raises(auth.AuthError, match="no such user"):
        auth.set_password(app_module.DB_PATH, "nobody@example.com", NEW)
    with pytest.raises(auth.AuthError):
        auth.set_password(app_module.DB_PATH, "ann@example.com", "short")
    assert auth.verify_password(users()[0]["PasswordHash"], PW)


def test_script_add_password_and_admin(client, monkeypatch):
    monkeypatch.setenv("USER_PASSWORD", PW)
    s = script()
    assert s.main(["add", "ann@example.com", "1"]) is None
    assert s.main(["add", "boss@example.com", "admin"]) is None
    ann, boss = users()
    assert ann["CustomerID"] == 1 and ann["IsAdmin"] == 0 and boss["IsAdmin"] == 1 and boss["CustomerID"] is None
    monkeypatch.setenv("USER_PASSWORD", NEW)
    assert s.main(["password", "ann@example.com"]) is None
    assert auth.verify_password(users()[0]["PasswordHash"], NEW)


def test_script_reports_errors_and_usage(client, monkeypatch):
    monkeypatch.setenv("USER_PASSWORD", "short")
    s = script()
    assert s.main(["add", "ann@example.com", "1"]).startswith("not done")
    assert s.main(["add", "ann@example.com", "abc"]) == s.__doc__
    assert s.main([]) == s.__doc__ and s.main(["nope", "x"]) == s.__doc__
