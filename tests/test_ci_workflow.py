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


def test_tests_job_runs_the_quality_and_security_gates():
    text = workflow()
    for needle in ("pip install -r requirements.txt -r requirements-dev.txt", "ruff check .",
                   "pip-audit -r requirements.txt", "gitleaks", "sha256sum -c", "fetch-depth: 0"):
        assert needle in text, needle


def test_coverage_floor_is_enforced_by_the_check_command():
    ini = open(os.path.join(ROOT, "pytest.ini"), encoding="utf-8").read()
    assert "--cov-fail-under=" in ini and "--cov=app" in ini


def test_review_workflow_installs_pinned_requirements():
    text = open(os.path.join(ROOT, ".github", "workflows", "review.yml"), encoding="utf-8").read()
    assert "pip install -r requirements.txt" in text and "pip install anthropic" not in text


def test_ruff_config_bans_the_footguns():
    cfg = open(os.path.join(ROOT, "ruff.toml"), encoding="utf-8").read()
    for rule in ("F", "B", "E722", "BLE001", "S307", "PLW0603"):
        assert f'"{rule}"' in cfg


EVAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "workflows", "review-eval.yml")


def eval_text():
    with open(EVAL, encoding="utf-8") as f:
        return f.read()


def test_eval_workflow_is_manual_only():
    text = eval_text()
    assert "workflow_dispatch:" in text
    assert "pull_request" not in text and "push:" not in text and "schedule:" not in text


def test_eval_workflow_only_runs_from_main_so_pr_code_never_sees_the_key():
    assert "github.ref == 'refs/heads/main'" in eval_text()


def test_eval_workflow_is_read_only_bounded_and_honours_the_kill_switch():
    text = eval_text()
    assert "contents: read" in text and "write" not in text
    assert "timeout-minutes:" in text and "AGENTS_ENABLED" in text


def test_eval_workflow_installs_pinned_requirements_and_runs_the_gate():
    text = eval_text()
    assert "pip install -r requirements.txt" in text and "python -m agents.review_eval" in text
    assert "secrets.ANTHROPIC_API_KEY" in text and "GITHUB_TOKEN" not in text


def all_workflows():
    folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "workflows")
    return {n: open(os.path.join(folder, n), encoding="utf-8").read() for n in os.listdir(folder) if n.endswith(".yml")}


def test_every_action_is_pinned_to_a_full_commit_sha():
    import re
    for name, text in all_workflows().items():
        for ref in re.findall(r"uses:\s*([^\s#]+)", text):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), f"{name}: {ref}"


def test_codeql_scans_python_and_javascript_with_read_only_contents():
    text = all_workflows()["codeql.yml"]
    assert "python" in text and "javascript" in text and "contents: read" in text and "timeout-minutes" in text


def test_reviewer_skips_fork_prs_which_have_no_key():
    assert "head.repo.full_name == github.repository" in all_workflows()["review.yml"]
