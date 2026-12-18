import pytest
from agents import merge as m


class Resp:
    def __init__(self, data=None, text="", status=200):
        self.data, self.text, self.status_code = data, text, status

    def json(self):
        return self.data


def fake_gh(checks, calls, merge_status=200):
    def gh(path, token, **kw):
        calls.append((kw.get("method", "GET"), path))
        if kw.get("headers", {}).get("Accept", "").endswith("diff"):
            return Resp(text="diff --git a/x b/x\n+new line")
        if path.endswith("/check-runs"):
            return Resp({"check_runs": checks})
        if path.endswith("/merge"):
            return Resp({"message": "nope"}, status=merge_status)
        if path.endswith("/reviews"):
            return Resp([{"state": "COMMENT", "body": "**Agent review: APPROVE**\n\nlooks fine"}])
        return Resp({"title": "t", "head": {"sha": "abc"}})
    return gh


OK = [{"name": "agent-review", "status": "completed", "conclusion": "success"}]
BAD = [{"name": "agent-review", "status": "completed", "conclusion": "failure"}]
RUNNING = [{"name": "agent-review", "status": "in_progress", "conclusion": None}]


def test_checks_state():
    assert m.checks_state([]) == "pending"
    assert m.checks_state(RUNNING) == "pending"
    assert m.checks_state(OK) == "passed"
    assert m.checks_state(OK + BAD) == "failed"


def test_pr_number():
    assert m.pr_number("https://github.com/o/r/pull/7") == 7
    assert m.pr_number('{"message":"Bad credentials"}') is None


def setup(monkeypatch, checks, **kw):
    calls = []
    monkeypatch.setattr(m, "gh", fake_gh(checks, calls, **kw))
    monkeypatch.setattr(m, "sync_main", lambda: calls.append("sync"))
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    return calls


def test_yes_merges_and_syncs(monkeypatch, capsys):
    calls = setup(monkeypatch, OK)
    assert m.review_and_merge("o/r", 1, "tok", ask=lambda p: "y") is True
    assert ("PUT", "/repos/o/r/pulls/1/merge") in calls and calls[-1] == "sync"
    out = capsys.readouterr().out
    assert "+new line" in out and "looks fine" in out


def test_no_leaves_pr_open(monkeypatch):
    calls = setup(monkeypatch, OK)
    assert m.review_and_merge("o/r", 1, "tok", ask=lambda p: "") is False
    assert not any(c[0] == "PUT" for c in calls if isinstance(c, tuple))


def test_failed_checks_never_prompt(monkeypatch):
    setup(monkeypatch, BAD)

    def boom(prompt):
        raise AssertionError("must not ask")

    assert m.review_and_merge("o/r", 1, "tok", ask=boom) is False


def test_pending_checks_time_out_without_prompt(monkeypatch):
    setup(monkeypatch, RUNNING)
    assert m.review_and_merge("o/r", 1, "tok", ask=lambda p: "y", wait=20) is False


def test_merge_error_is_reported(monkeypatch, capsys):
    setup(monkeypatch, OK, merge_status=405)
    assert m.review_and_merge("o/r", 1, "tok", ask=lambda p: "y") is False
    assert "nope" in capsys.readouterr().out


def test_closed_stdin_counts_as_no(monkeypatch):
    setup(monkeypatch, OK)

    def eof(prompt):
        raise EOFError

    assert m.review_and_merge("o/r", 1, "tok", ask=eof) is False


RULES = [{"type": "required_status_checks", "parameters": {"required_status_checks": [
    {"context": "tests"}, {"context": "agent-review"}]}}]


def auto_gh(rules, graphql=None, calls=None):
    calls = [] if calls is None else calls

    def gh(path, token, **kw):
        calls.append((kw.get("method", "GET"), path, kw.get("json")))
        if path.startswith("/repos/o/r/rules/"):
            return Resp(rules)
        if path == "/graphql":
            return Resp(graphql or {"data": {}})
        return Resp({"node_id": "PR_node"})
    return gh


def test_required_checks_ignores_other_rules(monkeypatch):
    monkeypatch.setattr(m, "gh", auto_gh([{"type": "deletion", "parameters": None}] + RULES))
    assert m.required_checks("o/r", "tok") == {"tests", "agent-review"}


def test_required_checks_survives_an_error_body(monkeypatch):
    monkeypatch.setattr(m, "gh", auto_gh({"message": "Not Found"}))
    assert m.required_checks("o/r", "tok") == set()


def test_auto_merge_refused_when_main_does_not_require_both_checks(monkeypatch):
    calls = []
    only_tests = [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "tests"}]}}]
    monkeypatch.setattr(m, "gh", auto_gh(only_tests, calls=calls))
    ok, msg = m.enable_auto_merge("o/r", 5, "tok")
    assert not ok and "agent-review" in msg
    assert not any(c[1] == "/graphql" for c in calls)


def test_auto_merge_enabled_sends_the_pr_node_id(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "gh", auto_gh(RULES, calls=calls))
    ok, msg = m.enable_auto_merge("o/r", 5, "tok")
    sent = [c for c in calls if c[1] == "/graphql"][0]
    assert ok and sent[0] == "POST" and sent[2]["variables"] == {"id": "PR_node"}
    assert "enablePullRequestAutoMerge" in sent[2]["query"] and "MERGE" in sent[2]["query"]


def test_auto_merge_reports_a_graphql_error(monkeypatch):
    monkeypatch.setattr(m, "gh", auto_gh(RULES, graphql={"errors": [{"message": "Auto merge is not allowed"}]}))
    ok, msg = m.enable_auto_merge("o/r", 5, "tok")
    assert not ok and "Auto merge is not allowed" in msg
