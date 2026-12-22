import json, os

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "worker", "wrangler.jsonc")


def config():
    with open(PATH, encoding="utf-8") as f:
        return json.load(f)  # no comments in the file, so plain JSON parses it


def test_worker_logs_and_traces_are_on_so_failures_can_be_found():
    assert config()["observability"]["enabled"] is True


def test_the_d1_binding_and_assets_are_unchanged():
    c = config()
    assert [d["binding"] for d in c["d1_databases"]] == ["DB"]
    assert c["assets"]["run_worker_first"] == ["/api/*"]
