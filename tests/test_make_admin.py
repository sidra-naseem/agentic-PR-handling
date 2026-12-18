import sqlite3
import pytest
import auth
from seed import make_db

PW = "a made-up passphrase"


def users(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("SELECT * FROM Users")]


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "t.db")
    make_db(p)
    return p


def test_make_admin_creates_an_admin_with_a_hashed_password(path):
    auth.make_admin(path, "owner@example.com", PW)
    (u,) = users(path)
    assert u["Email"] == "owner@example.com" and u["IsAdmin"] == 1
    assert PW not in u["PasswordHash"] and auth.verify_password(u["PasswordHash"], PW)


def test_make_admin_rejects_a_short_password(path):
    with pytest.raises(auth.AuthError, match="12"):
        auth.make_admin(path, "owner@example.com", "12@two")
    assert users(path) == []


def test_make_admin_rejects_a_bad_email(path):
    with pytest.raises(auth.AuthError):
        auth.make_admin(path, "nope", PW)


def test_make_admin_refuses_a_duplicate_ignoring_case(path):
    auth.make_admin(path, "owner@example.com", PW)
    with pytest.raises(auth.AuthError, match="exists"):
        auth.make_admin(path, "OWNER@example.com", PW)
    assert len(users(path)) == 1


def test_make_admin_adds_the_tables_to_an_existing_old_database(tmp_path):
    p = str(tmp_path / "old.db")
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE Customers (CustomerID INTEGER PRIMARY KEY, CustomerCache TEXT)")
    con.commit()
    con.close()
    auth.make_admin(p, "owner@example.com", PW)
    assert len(users(p)) == 1


def test_sql_in_the_email_is_not_executed(path):
    with pytest.raises(auth.AuthError):
        auth.make_admin(path, "x'); DROP TABLE Users;--@a.com", PW)
    assert users(path) == []
