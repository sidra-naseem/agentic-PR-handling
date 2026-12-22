import os, sqlite3, sys
import pytest
import auth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import make_admin


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    monkeypatch.setattr(make_admin.app, "DB_PATH", path)
    return path


def test_main_creates_the_admin_from_the_environment(db, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_PASSWORD", "made-up admin passphrase")
    assert make_admin.main(["boss@example.com"]) is None
    assert "admin created" in capsys.readouterr().out
    assert sqlite3.connect(db).execute("SELECT IsAdmin FROM Users").fetchall() == [(1,)]


def test_main_reports_a_weak_password_without_creating_anyone(db, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    assert "not created" in make_admin.main(["boss@example.com"])
    con = sqlite3.connect(db)
    auth.migrate(con)
    assert con.execute("SELECT COUNT(*) FROM Users").fetchone()[0] == 0


def test_main_without_an_email_returns_usage():
    assert "make_admin.py" in make_admin.main([])
