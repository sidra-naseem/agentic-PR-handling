import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUCKET = "cache-mgmt-backups"


def text(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def workflow():
    return text(".github", "workflows", "d1-backup.yml")


def test_backup_never_becomes_a_public_artifact():
    # The repo is public: artifacts of a public repo can be downloaded by any GitHub user.
    assert "upload-artifact" not in workflow()


def test_backup_goes_to_the_private_r2_bucket_on_the_remote_side():
    w = workflow()
    assert f"r2 object put {BUCKET}/" in w
    assert "--remote" in w.split("r2 object put")[1].splitlines()[0]


def test_backup_exports_the_database_named_in_wrangler_config():
    with open(os.path.join(ROOT, "worker", "wrangler.jsonc"), encoding="utf-8") as f:
        name = json.load(f)["d1_databases"][0]["database_name"]
    assert f"d1 export {name} --remote" in workflow()
    assert "<YOUR_DB_NAME>" not in workflow()


def test_backup_is_restore_checked_before_it_is_stored():
    w = workflow()
    assert w.index("backup_check.py") < w.index("r2 object put")


def test_backup_job_has_read_only_repo_permissions_and_no_other_secrets():
    w = workflow()
    assert "permissions:\n  contents: read" in w.replace("\r\n", "\n")
    assert w.count("secrets.") == 2
    assert "secrets.CLOUDFLARE_API_TOKEN" in w and "secrets.CLOUDFLARE_ACCOUNT_ID" in w


def test_backup_wrangler_version_is_pinned():
    assert "wrangler@" in workflow()
