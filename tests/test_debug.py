import pytest
import app as app_module


def test_debug_off_when_unset(monkeypatch):
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    assert app_module.debug_enabled() is False


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "2"])
def test_debug_off_unless_one(monkeypatch, value):
    monkeypatch.setenv("FLASK_DEBUG", value)
    assert app_module.debug_enabled() is False


def test_debug_on_when_one(monkeypatch):
    monkeypatch.setenv("FLASK_DEBUG", "1")
    assert app_module.debug_enabled() is True
