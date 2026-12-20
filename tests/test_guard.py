import subprocess, sys, os
import pytest
import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = {"/api/login", "/api/logout", "/api/signup", "/api/reset", "/api/me"}


def api_calls():
    """Every /api rule and method the app defines, so a new route cannot be forgotten."""
    for rule in app_module.app.url_map.iter_rules():
        if rule.rule.startswith("/api/") and rule.rule not in PUBLIC:
            url = rule.rule.replace("<int:cid>", "1").replace("<int:rid>", "1")
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                yield method, url


CALLS = sorted(api_calls())


def test_the_guard_covers_a_real_number_of_routes():
    assert len(CALLS) == 12


@pytest.mark.parametrize("method,url", CALLS)
def test_every_api_route_is_401_without_a_session(client, method, url):
    r = client.open(url, method=method, json={})
    assert r.status_code == 401 and r.get_json() == {"error": "login required"}


@pytest.mark.parametrize("method,url", CALLS)
def test_every_api_route_is_reachable_with_a_session(admin_client, method, url):
    assert admin_client.open(url, method=method, json={}).status_code != 401


@pytest.mark.parametrize("url", ["/api/me", "/api/columns?x=1", "/api//columns", "/api/customers/", "/api/Me/../customers"])
def test_odd_paths_do_not_slip_past_the_guard(client, url):
    assert client.get(url, follow_redirects=True).status_code in (401, 404)


def test_the_public_routes_stay_public(client):
    assert client.post("/api/login", json=[]).status_code == 400
    assert client.post("/api/signup", json={}).status_code == 400
    assert client.post("/api/reset", json={}).status_code == 400
    assert client.post("/api/logout", json={}).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_static_files_stay_public(client):
    for path in ("/", "/app.js", "/style.css"):
        assert client.get(path).status_code == 200


def test_logout_closes_the_guard_again(admin_client):
    assert admin_client.get("/api/columns").status_code == 200
    admin_client.post("/api/logout", json={})
    assert admin_client.get("/api/columns").status_code == 401


def test_smoke_script_passes_with_the_guard_on():
    r = subprocess.run([sys.executable, "scripts/smoke.py"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "401" in r.stdout
