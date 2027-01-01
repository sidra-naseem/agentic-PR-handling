import importlib.util, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("smoke", os.path.join(ROOT, "scripts", "smoke.py"))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def fake(fail_on=None):
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        if (method, path.split("?")[0].rstrip("0123456789")) == fail_on:
            return 500, {"error": "boom"}
        if method == "POST" and path == "/api/customers":
            return 200, {"id": 5}
        if method == "GET" and path.startswith("/api/routes"):
            return 200, [{"RouteID": 9}] if len([c for c in calls if c[1] == "/api/routes" and c[0] == "POST"]) > len([c for c in calls if c[1].endswith("bulk_delete")]) else []
        return 200, {"ok": True}
    return call, calls


def test_write_flow_sends_each_write_and_cleans_up():
    call, calls = fake()
    assert smoke.write_flow(call) == 0
    sent = [(m, p) for m, p, _ in calls]
    assert ("POST", "/api/customers") in sent and ("POST", "/api/routes") in sent
    assert ("PUT", "/api/routes/9") in sent and ("POST", "/api/routes/bulk_delete") in sent
    assert sent[-1] == ("DELETE", "/api/customers/5")
    route = next(b for m, p, b in calls if (m, p) == ("POST", "/api/routes"))
    assert route["CustomerID"] == 5 and route["SourceSet"] == "smoke" and set(smoke.COLS) <= set(route)
    assert next(b for m, p, b in calls if (m, p) == ("POST", "/api/routes/bulk_delete")) == {"ids": [9]}


def test_failed_write_step_fails_the_run_but_still_deletes_the_customer():
    call, calls = fake(fail_on=("PUT", "/api/routes/"))
    assert smoke.write_flow(call) == 1
    assert calls[-1][:2] == ("DELETE", "/api/customers/5")


def test_write_flow_creates_only_a_throwaway_customer():
    call, calls = fake()
    smoke.write_flow(call)
    name = next(b for m, p, b in calls if (m, p) == ("POST", "/api/customers"))["name"]
    assert name.startswith("smoke-") and len(name) > 10


def test_in_process_smoke_runs_the_write_flow():
    r = subprocess.run([sys.executable, "scripts/smoke.py"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok   write flow" in r.stdout


def test_edit_cannot_move_the_route_off_the_throwaway_customer():
    """PUT only ever sets COLS; CustomerID and SourceSet are not columns of that update, so the body must not carry them."""
    call, calls = fake()
    smoke.write_flow(call)
    body = next(b for m, p, b in calls if (m, p) == ("PUT", "/api/routes/9"))
    assert "CustomerID" not in smoke.COLS and "SourceSet" not in smoke.COLS
    assert set(body) == set(smoke.COLS) and body["Origin"] == "EDT"


def test_anonymous_live_checks_expect_401_on_the_api_404_on_unknown_pages_and_403_cross_origin(capsys):
    codes = {"/": 200, "/api/columns": 401, "/api/customers": 401, "/api/versions": 401, "/no-such-page": 404}
    assert smoke.anonymous(codes.get, lambda p, origin: 403) == 0
    assert smoke.anonymous({**codes, "/api/customers": 200}.get, lambda p, origin: 403) == 1
    assert smoke.anonymous(codes.get, lambda p, origin: 401) == 1
    assert "FAIL" in capsys.readouterr().out


def test_live_site_is_not_indexed_and_has_a_404_page():
    static = os.path.join(ROOT, "static")
    assert open(os.path.join(static, "robots.txt"), encoding="utf-8").read().split() == ["User-agent:", "*", "Disallow:", "/"]
    page = open(os.path.join(static, "404.html"), encoding="utf-8").read()
    assert "<title>" in page and 'href="/"' in page and "<script" not in page
    assert '"not_found_handling": "404-page"' in open(os.path.join(ROOT, "worker", "wrangler.jsonc"), encoding="utf-8").read()
