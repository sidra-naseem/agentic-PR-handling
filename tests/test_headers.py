import re
import pytest

EXPECTED = ["Content-Security-Policy", "Strict-Transport-Security", "X-Content-Type-Options",
            "Referrer-Policy", "Permissions-Policy"]


@pytest.mark.parametrize("path", ["/", "/api/me", "/api/columns", "/nope"])
def test_security_headers_on_every_response(client, path):
    r = client.get(path)
    for name in EXPECTED:
        assert r.headers.get(name), f"{name} missing on {path} ({r.status_code})"


def test_header_values(client):
    h = client.get("/").headers
    assert h["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "default-src 'self'" in h["Content-Security-Policy"]
    assert "max-age=" in h["Strict-Transport-Security"]
    assert h["Referrer-Policy"] == "no-referrer"
    assert "geolocation=()" in h["Permissions-Policy"]


def test_csp_allows_no_inline_script_or_style(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    for directive in ("script-src 'self'", "style-src 'self'", "base-uri 'self'", "form-action 'self'", "object-src 'none'"):
        assert directive in csp


@pytest.mark.parametrize("name", ["index.html", "app.js"])
def test_static_files_have_no_inline_handlers_or_styles(client, name):
    """Banned: the CSP blocks them. Use addEventListener or data-* attributes with delegation instead."""
    text = client.get("/" + name).get_data(as_text=True)
    assert not re.search(r"""\son[a-z]+\s*=\s*["']""", text)
    assert not re.search(r"""\sstyle\s*=""", text)
    assert "<style" not in text and "javascript:" not in text


def test_session_responses_vary_on_cookie(admin_client):
    """Flask below 3.1.3 skipped this header, letting a shared cache serve one user's response to another."""
    res = admin_client.get("/api/me")
    assert res.status_code == 200 and "Cookie" in res.headers.get("Vary", "")
