import datetime, importlib.util, os, sqlite3
import pytest
import app as app_module
import auth

OLD, NEW = "the old passphrase", "the new passphrase"


@pytest.fixture
def user(client):
    auth.make_admin(app_module.DB_PATH, "Ann@example.com", OLD)


def rows(sql):
    con = sqlite3.connect(app_module.DB_PATH)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute(sql)]


def reset(client, token, **body):
    return client.post("/api/reset", json={"email": "ann@example.com", "token": token, "password": NEW} | body)


def can_login_with(pw):
    return auth.verify_password(rows("SELECT PasswordHash FROM Users")[0]["PasswordHash"], pw)


def test_issue_reset_returns_a_token_and_stores_only_its_hash(user):
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    assert len(token) >= 32
    (row,) = rows("SELECT * FROM ResetTokens")
    assert token not in row["TokenHash"] and token not in row["ExpiresAt"]


def test_reset_with_a_valid_token_sets_the_new_password(client, user):
    token = auth.issue_reset(app_module.DB_PATH, "ANN@example.com")
    r = reset(client, token)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert can_login_with(NEW) and not can_login_with(OLD)


def test_token_works_once(client, user):
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    assert reset(client, token).status_code == 200
    assert reset(client, token, password="a third passphrase").status_code == 400
    assert can_login_with(NEW)


def test_new_token_replaces_the_old_one(client, user):
    first = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    second = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    assert reset(client, first).status_code == 400
    assert reset(client, second).status_code == 200


def test_expired_token_is_refused(client, user):
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("UPDATE ResetTokens SET ExpiresAt='2000-01-01T00:00:00+00:00'")
    con.commit()
    assert reset(client, token).status_code == 400 and can_login_with(OLD)


def test_wrong_token_unknown_email_and_other_users_token_give_the_same_answer(client, user):
    auth.make_admin(app_module.DB_PATH, "bob@example.com", OLD)
    token = auth.issue_reset(app_module.DB_PATH, "bob@example.com")
    answers = [reset(client, "x" * 43), reset(client, token), reset(client, token, email="nobody@example.com")]
    assert {a.status_code for a in answers} == {400}
    assert len({a.get_data() for a in answers}) == 1
    assert can_login_with(OLD)


def test_weak_password_is_400_and_keeps_the_token(client, user):
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    assert reset(client, token, password="short").status_code == 400
    assert reset(client, token).status_code == 200


@pytest.mark.parametrize("kw", [{"data": "email=a"}, {"json": [1]}, {"json": {"email": 5, "token": 5, "password": NEW}}])
def test_bad_bodies_are_400(client, user, kw):
    assert client.post("/api/reset", **kw).status_code == 400


def test_sql_in_token_or_email_is_just_a_failed_reset(client, user):
    r = reset(client, "' OR '1'='1", email="' OR '1'='1")
    assert r.status_code == 400 and can_login_with(OLD)


def test_issue_reset_for_an_unknown_user_is_an_error(user):
    with pytest.raises(auth.AuthError):
        auth.issue_reset(app_module.DB_PATH, "nobody@example.com")


def test_reset_script_prints_a_token_that_works(client, user, capsys):
    spec = importlib.util.spec_from_file_location("rp", os.path.join(os.path.dirname(__file__), "..", "scripts", "reset_password.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["ann@example.com"]) is None
    token = next(w for w in capsys.readouterr().out.split() if len(w) >= 32)
    assert reset(client, token).status_code == 200
    assert mod.main(["nobody@example.com"]).startswith("no reset")
    assert mod.main([]) == mod.__doc__
