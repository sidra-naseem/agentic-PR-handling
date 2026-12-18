import importlib.util, os, sqlite3
import pytest
import auth

VECTOR = "pbkdf2-sha256$100000$AAECAwQFBgcICQoLDA0ODw==$7zl1a6SQ28v518T4u5HpCbZqJkbBnXsxQRgmH5HnIpc="
VECTOR_PW = "made-up vector passphrase"
PW = "a made-up passphrase"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_pbkdf2_hash_matches_the_vector_the_worker_tests_use():
    assert auth.pbkdf2_hash(VECTOR_PW, bytes(range(16))) == VECTOR


def test_pbkdf2_hash_is_salted_and_hides_the_password():
    a, b = auth.pbkdf2_hash(PW), auth.pbkdf2_hash(PW)
    assert a != b and PW not in a and a.startswith("pbkdf2-sha256$100000$")


def test_sql_creates_a_user_row_that_a_database_accepts():
    con = sqlite3.connect(":memory:")
    con.executescript(auth.SCHEMA)
    con.executescript(auth.worker_user_sql("Ann@Example.com", PW, 3) + auth.worker_user_sql("boss@example.com", PW, None))
    rows = con.execute("SELECT Email, IsAdmin, CustomerID, PasswordHash FROM Users ORDER BY UserID").fetchall()
    assert [r[:3] for r in rows] == [("Ann@Example.com", 0, 3), ("boss@example.com", 1, None)]
    assert PW not in str(rows)


def test_sql_refuses_weak_passwords_and_bad_emails_and_escapes_quotes():
    with pytest.raises(auth.AuthError):
        auth.worker_user_sql("a@x.com", "short", 1)
    with pytest.raises(auth.AuthError):
        auth.worker_user_sql("nope", PW, 1)
    con = sqlite3.connect(":memory:")
    con.executescript(auth.SCHEMA)
    con.executescript(auth.worker_user_sql("o'brien@example.com", PW, 1))
    assert con.execute("SELECT Email FROM Users").fetchone()[0] == "o'brien@example.com"


def test_script_prints_sql_and_reports_errors(monkeypatch, capsys):
    monkeypatch.setenv("USER_PASSWORD", PW)
    spec = importlib.util.spec_from_file_location("wu", os.path.join(ROOT, "scripts", "worker_user.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["ann@example.com", "2"]) is None
    out = capsys.readouterr().out
    assert "INSERT INTO Users" in out and PW not in out and "pbkdf2-sha256$" in out
    assert mod.main(["boss@example.com", "admin"]) is None
    assert mod.main(["x"]) == mod.__doc__ and mod.main(["ann@example.com", "abc"]) == mod.__doc__
    monkeypatch.setenv("USER_PASSWORD", "short")
    assert mod.main(["ann@example.com", "2"]).startswith("not done")


def test_export_writes_the_auth_schema_for_an_existing_d1(tmp_path):
    import sys
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import export_d1
    export_d1.export(str(tmp_path))
    text = (tmp_path / "auth_schema.sql").read_text()
    assert "CREATE TABLE IF NOT EXISTS Users" in text and "LoginFailures" in text and "INSERT" not in text
    assert text == open(os.path.join(ROOT, "worker", "auth_schema.sql")).read()
