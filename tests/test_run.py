import json
from agents import run


def test_slug_is_readable_and_unique_per_run():
    import datetime
    now = datetime.datetime(2027, 1, 1, 9, 30)
    assert run.slug("Make the Header GREEN!", now) == "agent/make-the-header-green-01010930"
    assert len(run.slug("x" * 100, now)) <= 55
    assert run.slug("\u00fc\u00f1", now).startswith("agent/task-")


def test_violations():
    assert run.violations([], 0) == ["no changes were made"]
    assert "protected path touched" in run.violations([".github/w.yml"], 5)
    assert "protected path touched" in run.violations(["CLAUDE.md"], 5)
    assert any("too large" in v for v in run.violations(["app.py", "tests/test_t.py"], 999))
    assert run.violations(["app.py"], 5) == ["code changed without tests"]
    assert run.violations(["static/style.css"], 5) == []
    assert run.violations(["app.py", "tests/test_t.py"], 5) == []


def test_ledger_sums_today_only(tmp_path):
    path = str(tmp_path / "l.jsonl")
    assert run.spent_today(path) == 0
    run.log_run("a", "b", 0.5, "committed", path)
    run.log_run("c", "d", 0.25, "rejected", path)
    with open(path, "a") as f:
        f.write(json.dumps(dict(date="2000-01-01", task="old", branch="x", cost=9, outcome="x")) + "\n")
    assert run.spent_today(path) == 0.75


def test_build_cmd_limits_tools_and_budget(monkeypatch):
    monkeypatch.setattr(run, "claude_bin", lambda: "claude")
    cmd = run.build_cmd("do it", 0.5)
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.5"
    assert "Bash(git *)" in cmd[cmd.index("--disallowedTools") + 1]
    assert "-p" in cmd and "--no-session-persistence" in cmd


import types


def fake_subprocess(monkeypatch, node_ok=True):
    calls = []

    def run_(cmd, **kw):
        calls.append(cmd)
        failed = cmd[0] == "node" and not node_ok
        return types.SimpleNamespace(returncode=1 if failed else 0, stdout="3 passed in 0.1s")

    monkeypatch.setattr(run.subprocess, "run", run_)
    return calls


def test_only_the_check_commands_are_allowed_not_any_python_or_node():
    assert "Bash(node --test tests/worker)" in run.TOOLS and "Bash(python -m pytest *)" in run.TOOLS
    assert "Bash(python *)" not in run.TOOLS and "Bash(node *)" not in run.TOOLS
    for rule in ("Bash(git *)", "Read(./.env*)", "Read(./cache_data.db)", "WebFetch"):
        assert rule in run.DENY


def test_checks_run_node_tests_when_present(monkeypatch):
    calls = fake_subprocess(monkeypatch)
    monkeypatch.setattr(run, "js_tests", lambda: True)
    ok, evidence = run.checks()
    assert ok and ["node", "--test", "tests/worker"] in calls
    assert "node tests passed" in evidence


def test_failing_node_tests_fail_the_checks(monkeypatch):
    fake_subprocess(monkeypatch, node_ok=False)
    monkeypatch.setattr(run, "js_tests", lambda: True)
    ok, evidence = run.checks()
    assert not ok and "node tests failed" in evidence


def test_checks_skip_node_without_js_tests(monkeypatch):
    calls = fake_subprocess(monkeypatch)
    monkeypatch.setattr(run, "js_tests", lambda: False)
    ok, evidence = run.checks()
    assert ok and not any(c[0] == "node" for c in calls)
    assert evidence == "3 passed in 0.1s"


def test_numstat_lines_counts_code_only():
    out = "10\t2\tapp.py\n300\t0\ttests/test_a.py\n-\t-\timg.png\n40\t0\tworker/schema.sql\n"
    assert run.numstat_lines(out) == 12


def test_the_agent_gets_no_tokens_or_passwords():
    env = {"PATH": "p", "GH_TOKEN": "x", "GITHUB_TOKEN": "x", "SMOKE_PASSWORD": "x", "SESSION_SECRET": "x",
           "CLOUDFLARE_API_TOKEN": "x", "AWS_SECRET_ACCESS_KEY": "x", "ANTHROPIC_API_KEY": "own", "HOME": "h"}
    assert run.agent_env(env) == {"PATH": "p", "ANTHROPIC_API_KEY": "own", "HOME": "h"}


def test_writes_outside_the_allowed_paths_are_rejected():
    assert any("outside the writable paths" in v for v in run.violations(["docs/x.md", "tests/test_a.py"], 1))
    assert any("outside" in v for v in run.violations(["pyproject.toml"], 1))
    assert run.violations(["static/app.js", "tests/test_a.py"], 1) == []


def staged(files):
    return lambda name: files.get(name)


def test_leaks_flag_secrets_data_files_big_files_and_real_customer_names():
    fake_key = "sk-ant-" + "a" * 30
    files = {"tests/test_a.py": f"KEY = '{fake_key}'", "scripts/dump.sql": "INSERT ...",
             "static/app.js": "x" * (run.MAX_FILE_BYTES + 1), "tests/test_b.py": "name = 'Acme Travel'"}
    found = " | ".join(run.leaks(list(files), staged(files), ["Acme Travel"]))
    for what in ("looks like a secret", "scripts/dump.sql: data file", "larger than", "real customer name"):
        assert what in found


def test_leaks_pass_an_ordinary_change():
    files = {"app.py": "def f():\n    return 1\n", "tests/test_a.py": "def test_f():\n    assert f() == 1\n"}
    assert run.leaks(list(files), staged(files), ["Acme Travel"]) == []


def test_customer_names_is_empty_without_a_database(tmp_path):
    assert run.customer_names(str(tmp_path / "none.db")) == []


def test_titles_are_conventional_commits():
    assert run.title("make the header green") == "feat: make the header green"
    assert run.title("fix(ui): stop double submit") == "fix(ui): stop double submit"
    assert len(run.title("x" * 200)) == 70


def test_a_failed_cli_run_shows_its_error():
    import types
    out = types.SimpleNamespace(returncode=2, stderr="line1\nAuthentication failed", stdout="")
    assert "claude exited 2" in run.agent_error(out) and "Authentication failed" in run.agent_error(out)
    assert run.agent_error(types.SimpleNamespace(returncode=0, stderr="", stdout="")) == ""


def test_ledger_skips_a_corrupt_line(tmp_path):
    path = tmp_path / "l.jsonl"
    path.write_text("not json\n", encoding="utf-8")
    run.log_run("a", "b", 0.5, "committed", str(path))
    assert run.spent_today(str(path)) == 0.5


def test_draft_is_the_default_and_the_title_is_conventional(monkeypatch):
    sent = {}
    monkeypatch.setattr(run, "repo_slug", lambda: "o/r")
    monkeypatch.setenv("GH_TOKEN", "tok")
    monkeypatch.setattr(run.requests, "post", lambda url, **kw: sent.update(kw["json"]) or types.SimpleNamespace(text="",
        json=lambda: {"html_url": "https://github.com/o/r/pull/1"}))
    assert run.open_pr("agent/x", "add a button", "3 passed").endswith("/pull/1")
    assert sent["draft"] is True and sent["title"] == "feat: add a button"
