import sqlite3
import pytest
from werkzeug.security import generate_password_hash
import auth
import app as app_module
from seed import make_db


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    make_db(path)
    con = sqlite3.connect(path)
    auth.migrate(con)
    con.close()
    monkeypatch.setattr(app_module, "DB_PATH", path)
    monkeypatch.setattr(app_module.app, "secret_key", "test-only-key-not-a-secret")
    c = app_module.app.test_client()
    c.environ_base["HTTP_ORIGIN"] = "http://localhost"  # browsers always send Origin on writes
    return c


ADMIN_PW = "made-up admin passphrase"


def log_in(client, email, password):
    r = client.post("/api/login", json={"email": email, "password": password})
    assert r.status_code == 200
    return client


@pytest.fixture
def admin_client(client):
    import auth
    auth.make_admin(app_module.DB_PATH, "admin@example.com", ADMIN_PW)
    return log_in(client, "admin@example.com", ADMIN_PW)


@pytest.fixture(autouse=True)
def fast_hashes(monkeypatch):
    """Same scrypt, tiny cost, so the suite stays quick. Production keeps werkzeug's default cost."""
    monkeypatch.setattr(auth, "hash_password", lambda p: generate_password_hash(p, method="scrypt:1024:8:1"))
