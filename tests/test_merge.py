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
