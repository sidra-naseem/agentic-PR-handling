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


def test_build_cmd_uses_implementer_agent(monkeypatch):
    monkeypatch.setattr(run, "claude_bin", lambda: "claude")
    cmd = run.build_cmd("do it", 0.5)
    assert cmd[cmd.index("--agent") + 1] == "implementer"
