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
