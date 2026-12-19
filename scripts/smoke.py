"""Smoke test: python scripts/smoke.py [base_url]. No URL = in-process app on a temp DB.
Live URL with SMOKE_EMAIL and SMOKE_PASSWORD set: logs in first and expects 401 without a login."""
import os, secrets, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def main():
    if len(sys.argv) > 1:
        import requests
        base, email, pw = sys.argv[1].rstrip("/"), os.environ.get("SMOKE_EMAIL"), os.environ.get("SMOKE_PASSWORD")
        if not (email and pw):
            return run(lambda p: requests.get(base + p, timeout=10).status_code)
        s = requests.Session()
        if s.post(base + "/api/login", json={"email": email, "password": pw}, timeout=10).status_code != 200:
            print("FAIL login")
            return 1
        return run(lambda p: s.get(base + p, timeout=10).status_code, lambda p: requests.get(base + p, timeout=10).status_code)
    import app, auth, seed
    path = os.path.join(tempfile.mkdtemp(), "smoke.db")
    seed.make_db(path)
    app.DB_PATH = path
    app.app.secret_key, password = secrets.token_hex(16), secrets.token_urlsafe(16)
    auth.make_admin(path, "smoke@example.com", password)
    client, anon = app.app.test_client(), app.app.test_client()
    client.post("/api/login", json={"email": "smoke@example.com", "password": password})
    return run(lambda p: client.get(p).status_code, lambda p: anon.get(p).status_code)


if __name__ == "__main__":
    sys.exit(main())
