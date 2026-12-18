import pytest
import app as app_module
from seed import make_db


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    make_db(path)
    monkeypatch.setattr(app_module, "DB_PATH", path)
    monkeypatch.setattr(app_module.app, "secret_key", "test-only-key-not-a-secret")
    return app_module.app.test_client()
