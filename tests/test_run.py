import json
from agents import run


def test_slug():
    assert run.slug("Make the Header GREEN!") == "agent/make-the-header-green"
    assert len(run.slug("x" * 100)) <= 46


def test_violations():
    assert run.violations([], 0) == ["no changes were made"]
    assert "protected path touched" in run.violations([".github/w.yml"], 5)
    assert "protected path touched" in run.violations(["CLAUDE.md"], 5)
    assert any("too large" in v for v in run.violations(["app.py", "tests/t.py"], 999))
    assert run.violations(["app.py"], 5) == ["code changed without tests"]
    assert run.violations(["static/style.css"], 5) == []
    assert run.violations(["app.py", "tests/t.py"], 5) == []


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


def test_node_is_an_allowed_tool():
    assert "Bash(node *)" in run.TOOLS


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


def test_auto_merge_enables_and_logs(monkeypatch, capsys):
    rows = []
    monkeypatch.setattr(run, "repo_slug", lambda: "o/r")
    monkeypatch.setenv("GH_TOKEN", "tok")
    monkeypatch.setattr(run, "enable_auto_merge", lambda repo, pr, token: (True, "enabled " + str(pr)))
    monkeypatch.setattr(run, "log_run", lambda *a: rows.append(a))
    run.auto_merge("task", "agent/x", "https://github.com/o/r/pull/9")
    assert "enabled 9" in capsys.readouterr().out
    assert rows == [("task", "agent/x", 0, "auto-merge enabled")]


def test_auto_merge_refusal_is_logged(monkeypatch):
    rows = []
    monkeypatch.setattr(run, "repo_slug", lambda: "o/r")
    monkeypatch.setenv("GH_TOKEN", "tok")
    monkeypatch.setattr(run, "enable_auto_merge", lambda *a: (False, "refused"))
    monkeypatch.setattr(run, "log_run", lambda *a: rows.append(a))
    run.auto_merge("task", "agent/x", "https://github.com/o/r/pull/9")
    assert rows[0][3] == "auto-merge refused"


def test_auto_merge_skipped_without_a_pr(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(run, "enable_auto_merge", lambda *a: called.append(a))
    run.auto_merge("task", "agent/x", "https://github.com/o/r/compare/main...x (set GH_TOKEN to auto-open)")
    assert not called and "skipped" in capsys.readouterr().out


def test_numstat_lines_counts_code_only():
    out = "10\t2\tapp.py\n300\t0\ttests/test_a.py\n-\t-\timg.png\n40\t0\tworker/schema.sql\n"
    assert run.numstat_lines(out) == 12
