import os, subprocess, sys
import pytest
import auth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PW = "correct horse battery"


def test_hash_is_not_the_password():
    assert PW not in auth.hash_password(PW)


def test_same_password_gives_different_hashes():
    assert auth.hash_password(PW) != auth.hash_password(PW)


def test_verify_accepts_right_and_rejects_wrong_password():
    h = auth.hash_password(PW)
    assert auth.verify_password(h, PW) is True
    assert auth.verify_password(h, PW + "x") is False


@pytest.mark.parametrize("bad", ["", "not-a-hash", "scrypt:broken$x$y"])
def test_verify_rejects_a_malformed_hash(bad):
    assert auth.verify_password(bad, PW) is False


@pytest.mark.parametrize("pw", ["", "short", "x" * 11, "x" * 129, None, 123456789012])
def test_password_error_rejects_bad_passwords(pw):
    assert auth.password_error(pw)


@pytest.mark.parametrize("pw", ["x" * 12, "x" * 128, "pass word with spaces"])
def test_password_error_accepts_12_to_128_characters(pw):
    assert auth.password_error(pw) is None


@pytest.mark.parametrize("email", ["a@x.com", "A.B+c@mail.example.org"])
def test_email_error_accepts_valid(email):
    assert auth.email_error(email) is None


@pytest.mark.parametrize("email", ["", "no-at.com", "a@b", "a b@x.com", "a@x.com\n", None, "a@" + "x" * 250 + ".com"])
def test_email_error_rejects_invalid(email):
    assert auth.email_error(email)


def test_seeded_db_has_the_auth_tables(client):
    import sqlite3, app
    names = {r[0] for r in sqlite3.connect(app.DB_PATH).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"Users", "AuthEvents", "UserCustomers"} <= names


def test_user_email_is_unique_ignoring_case(client):
    import sqlite3, app
    con = sqlite3.connect(app.DB_PATH)
    con.execute("INSERT INTO Users(Email, PasswordHash) VALUES ('a@x.com', 'h')")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO Users(Email, PasswordHash) VALUES ('A@X.COM', 'h')")


def test_require_secret_refuses_a_missing_or_blank_key():
    for env in ({}, {"SECRET_KEY": ""}, {"SECRET_KEY": "   "}):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            auth.require_secret(env)


def test_require_secret_returns_the_key():
    assert auth.require_secret({"SECRET_KEY": "k" * 32}) == "k" * 32


def test_app_refuses_to_start_without_secret_key():
    env = {k: v for k, v in os.environ.items() if k != "SECRET_KEY"}
    r = subprocess.run([sys.executable, "app.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "SECRET_KEY" in r.stderr
