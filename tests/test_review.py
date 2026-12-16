from agents import review as r


def f(*names):
    return [{"filename": n} for n in names]


def test_precheck_draft_skips():
    assert r.precheck(f("app.py"), 5, True)[0] == "SKIP"


def test_precheck_protected_path_escalates():
    assert r.precheck(f(".github/workflows/x.yml"), 5, False)[0] == "ESCALATE"
    assert r.precheck(f("AGENTS.md"), 5, False)[0] == "ESCALATE"


def test_precheck_big_diff_escalates():
    assert r.precheck(f("app.py"), r.MAX_LINES + 1, False)[0] == "ESCALATE"


def test_precheck_docs_only_approves():
    assert r.precheck(f("README.md"), 5, False)[0] == "APPROVE"


def test_precheck_normal_change_goes_to_model():
    assert r.precheck(f("app.py", "tests/test_api.py"), 20, False) is None


def test_needs_tests():
    assert r.needs_tests(f("app.py"))
    assert not r.needs_tests(f("app.py", "tests/test_api.py"))
    assert not r.needs_tests(f("static/style.css"))


def test_approve_without_tests_is_escalated():
    ok = {"verdict": "APPROVE", "summary": "fine", "comments": []}
    assert r.final_verdict(ok, f("app.py"))["verdict"] == "ESCALATE"
    assert r.final_verdict(ok, f("app.py", "tests/t.py"))["verdict"] == "APPROVE"


def test_parse_good_and_bad_output():
    good = '{"verdict":"REQUEST_CHANGES","summary":"s","comments":[]}'
    assert r.parse(good)["verdict"] == "REQUEST_CHANGES"
    assert r.parse("not json")["verdict"] == "ESCALATE"
    assert r.parse('{"verdict":"MERGE_NOW","summary":"","comments":[]}')["verdict"] == "ESCALATE"


def test_parse_limits_comments():
    many = [{"path": "a", "line": 1, "body": "b"}] * 50
    out = r.parse('{"verdict":"APPROVE","summary":"s","comments":%s}' % str(many).replace("'", '"'))
    assert len(out["comments"]) == 10


import json
import types
import pytest


def test_claude_dir_is_protected():
    assert r.precheck(f(".claude/agents/reviewer.md"), 5, False)[0] == "ESCALATE"


def test_review_cmd_has_no_tools_and_a_cap(monkeypatch):
    monkeypatch.setattr(r, "claude_bin", lambda: "claude")
    cmd = r.build_cmd()
    assert cmd[cmd.index("--agent") + 1] == "reviewer"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--max-budget-usd" in cmd and "--no-session-persistence" in cmd


def fake_run(stdout, code=0):
    return lambda *a, **k: types.SimpleNamespace(stdout=stdout, returncode=code)


def test_ask_model_reads_cli_reply_and_sends_diff_on_stdin(monkeypatch):
    seen = {}
    reply = json.dumps({"result": '```json\n{"verdict":"APPROVE","summary":"ok","comments":[]}\n```'})

    def run(cmd, **kw):
        seen.update(kw)
        return types.SimpleNamespace(stdout=reply, returncode=0)

    monkeypatch.setattr(r, "claude_bin", lambda: "claude")
    monkeypatch.setattr(r.subprocess, "run", run)
    assert r.ask_model("t", "b", "DIFF")["verdict"] == "APPROVE"
    assert "<diff>\nDIFF" in seen["input"]


def test_ask_model_failure_escalates(monkeypatch):
    monkeypatch.setattr(r, "claude_bin", lambda: "claude")
    monkeypatch.setattr(r.subprocess, "run", fake_run("", 1))
    assert r.ask_model("t", "b", "d")["verdict"] == "ESCALATE"


def test_ask_model_timeout_escalates(monkeypatch):
    def boom(*a, **k):
        raise r.subprocess.TimeoutExpired("claude", 1)

    monkeypatch.setattr(r, "claude_bin", lambda: "claude")
    monkeypatch.setattr(r.subprocess, "run", boom)
    assert r.ask_model("t", "b", "d")["verdict"] == "ESCALATE"


def test_main_refuses_off_main(monkeypatch):
    monkeypatch.setattr(r, "current_branch", lambda: "agent/x")
    with pytest.raises(SystemExit, match="main"):
        r.main(["1"])


def test_main_honours_kill_switch(monkeypatch):
    monkeypatch.setenv("AGENTS_ENABLED", "false")
    with pytest.raises(SystemExit, match="disabled"):
        r.main(["1"])
