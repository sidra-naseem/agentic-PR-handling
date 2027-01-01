"""Smoke test: python scripts/smoke.py [base_url]. No URL = in-process app on a temp DB.
Live URL without credentials: the page loads, every API check answers 401, an unknown page answers 404 and a
cross-origin write is refused. With SMOKE_EMAIL and SMOKE_PASSWORD set: logs in first and expects 401 without a login.
The write flow (throwaway customer: add route, edit, export, bulk delete, delete customer) always runs in
process; against a live URL it runs only with SMOKE_WRITE=1 and an admin login, and deletes what it made."""
import os, secrets, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import COLS, STR_COLS

CHECKS = ["/", "/api/columns", "/api/customers", "/api/versions"]


def run(get, anon=None):
    bad = [p for p in CHECKS if get(p) != 200]
    for p in CHECKS:
        print("FAIL" if p in bad else "ok  ", p)
    if anon:
        status = anon("/api/customers")
        print("ok  " if status == 401 else "FAIL", "/api/customers without login ->", status)
        bad += [] if status == 401 else ["anon"]
    return 1 if bad else 0


def anonymous(get, post):
    """Live checks that need no account. get(path) and post(path, origin) return status codes."""
    want = [("/", 200)] + [(p, 401) for p in CHECKS[1:]] + [("/no-such-page", 404)]
    bad = []
    for path, code in want:
        status = get(path)
        print("ok  " if status == code else "FAIL", path, "->", status, f"(want {code})")
        bad += [] if status == code else [path]
    status = post("/api/routes", "https://cross-origin.invalid")
    print("ok  " if status == 403 else "FAIL", "cross-origin write ->", status, "(want 403)")
    return 1 if bad or status != 403 else 0


def write_flow(call):
    """call(method, path, body=None) -> (status, json). Touches only a customer it creates, always removed."""
    cid, step = None, "start"

    def do(name, method, path, body=None, want=200):
        nonlocal step
        step = name
        status, data = call(method, path, body)
        if status != want:
            raise RuntimeError(f"{name}: {method} {path} -> {status}")
        return data

    try:
        cid = do("add customer", "POST", "/api/customers", {"name": "smoke-" + secrets.token_hex(6)})["id"]
        row = {c: "SMK" if c in STR_COLS else 1 for c in COLS}
        do("add route", "POST", "/api/routes", row | {"CustomerID": cid, "SourceSet": "smoke"})
        listing = f"/api/routes?customer_id={cid}&version=smoke"
        rows = do("list route", "GET", listing)
        if len(rows) != 1:
            raise RuntimeError(f"list route: expected 1 row, got {len(rows)}")
        rid = rows[0]["RouteID"]
        do("edit route", "PUT", f"/api/routes/{rid}", row | {"Origin": "EDT"})
        do("export", "GET", f"/api/export?customer_id={cid}&version=smoke")
        do("bulk delete", "POST", "/api/routes/bulk_delete", {"ids": [rid]})
        if do("list after delete", "GET", listing):
            raise RuntimeError("list after delete: route still there")
    except RuntimeError as e:
        print("FAIL", "write flow:", e)
        return 1
    finally:
        if cid is not None:
            status, _ = call("DELETE", f"/api/customers/{cid}")
            if status != 200:
                print("FAIL cleanup: delete customer", cid, "->", status, "(remove it by hand)")
    print("ok   write flow")
    return 0


def main():
    if len(sys.argv) > 1:
        import requests
        base, email, pw = sys.argv[1].rstrip("/"), os.environ.get("SMOKE_EMAIL"), os.environ.get("SMOKE_PASSWORD")
        if not (email and pw):
            return anonymous(lambda p: requests.get(base + p, timeout=10).status_code,
                             lambda p, origin: requests.post(base + p, json={}, headers={"Origin": origin}, timeout=10).status_code)
        s = requests.Session()
        if s.post(base + "/api/login", json={"email": email, "password": pw}, timeout=10).status_code != 200:
            print("FAIL login")
            return 1
        code = run(lambda p: s.get(base + p, timeout=10).status_code, lambda p: requests.get(base + p, timeout=10).status_code)
        if os.environ.get("SMOKE_WRITE") == "1":
            def call(method, path, body=None):
                r = s.request(method, base + path, json=body, headers={"Origin": base}, timeout=15)
                return r.status_code, r.json() if "json" in r.headers.get("Content-Type", "") else None
            code |= write_flow(call)
        return code
    import app, auth, seed
    path = os.path.join(tempfile.mkdtemp(), "smoke.db")
    seed.make_db(path)
    app.DB_PATH = path
    app.app.secret_key, password = secrets.token_hex(16), secrets.token_urlsafe(16)
    auth.make_admin(path, "smoke@example.com", password)
    client, anon = app.app.test_client(), app.app.test_client()
    client.post("/api/login", json={"email": "smoke@example.com", "password": password})
    def call(method, path, body=None):
        r = client.open(path, method=method, json=body, headers={"Origin": "http://localhost"})
        return r.status_code, r.get_json(silent=True)
    return run(lambda p: client.get(p).status_code, lambda p: anon.get(p).status_code) | write_flow(call)


if __name__ == "__main__":
    sys.exit(main())
