import json, os, re
import app

WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "worker")


def test_worker_cols_match_app_cols():
    src = open(os.path.join(WORKER, "index.js"), encoding="utf-8").read()
    found = re.search(r"export const COLS = (\[.*?\]);", src, re.S)
    assert found, "worker/index.js must define `export const COLS = [...];`"
    assert json.loads(found.group(1)) == app.COLS


def test_wrangler_config_binds_assets_and_d1():
    src = open(os.path.join(WORKER, "wrangler.jsonc"), encoding="utf-8").read()
    cfg = json.loads(re.sub(r"^\s*//.*$", "", src, flags=re.M))
    assert cfg["name"] == "cache-mgmt" and cfg["main"] == "index.js"
    assert cfg["assets"]["directory"] == "../static"
    assert cfg["assets"]["run_worker_first"] == ["/api/*"]
    assert cfg["d1_databases"][0]["binding"] == "DB"
