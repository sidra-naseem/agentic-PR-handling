"""Smoke test: python scripts/smoke.py [base_url]. No URL = in-process app on a temp DB."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CHECKS = ["/", "/api/columns", "/api/customers", "/api/versions"]


def run(get):
    bad = [p for p in CHECKS if get(p) != 200]
    for p in CHECKS:
        print("FAIL" if p in bad else "ok  ", p)
    return 1 if bad else 0


def main():
    if len(sys.argv) > 1:
        import requests
        return run(lambda p: requests.get(sys.argv[1].rstrip("/") + p, timeout=10).status_code)
    import app, seed
    path = os.path.join(tempfile.mkdtemp(), "smoke.db")
    seed.make_db(path)
    app.DB_PATH = path
    client = app.app.test_client()
    return run(lambda p: client.get(p).status_code)


if __name__ == "__main__":
    sys.exit(main())
