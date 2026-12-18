import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, ".github", "workflows", "tests.yml")


def workflow():
    return open(PATH, encoding="utf-8").read()


def test_tests_workflow_runs_every_check_on_pull_requests():
    text = workflow()
    for needle in ("pull_request:", "python -m pytest -q", "python scripts/smoke.py", "node --test"):
        assert needle in text


def test_tests_job_is_named_tests_and_is_bounded():
    text = workflow()
    assert "\n  tests:\n" in text and "timeout-minutes:" in text
    assert "cancel-in-progress: true" in text


def test_tests_workflow_has_read_only_permissions_and_no_secrets():
    text = workflow()
    assert "contents: read" in text and "secrets." not in text
