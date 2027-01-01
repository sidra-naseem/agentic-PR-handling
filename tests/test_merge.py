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


OK = [{"name": "agent-review", "status": "completed", "conclusion": "success"},
      {"name": "tests", "status": "completed", "conclusion": "success"}]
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


def test_a_skipped_review_is_not_a_pass():
    skipped = [{"name": "agent-review", "status": "completed", "conclusion": "skipped"},
               {"name": "tests", "status": "completed", "conclusion": "success"}]
    assert m.checks_state(skipped) == "failed"
    assert m.checks_state(OK[1:]) == "failed"  # agent-review never ran


def never(prompt):
    raise AssertionError("must not ask")


def test_a_draft_is_never_offered(monkeypatch):
    setup(monkeypatch, OK)
    real = m.gh
    monkeypatch.setattr(m, "gh", lambda path, token, **kw: Resp({"title": "t", "draft": True, "head": {"sha": "abc"}})
                        if path.endswith("/pulls/1") and not kw.get("headers") else real(path, token, **kw))
    assert m.review_and_merge("o/r", 1, "tok", ask=never) is False


def test_a_diff_too_long_to_show_whole_is_never_offered(monkeypatch, capsys):
    setup(monkeypatch, OK)
    real = m.gh
    long_diff = "\n".join(f"+line {i}" for i in range(m.MAX_DIFF_LINES + 1))
    monkeypatch.setattr(m, "gh", lambda path, token, **kw: Resp(text=long_diff)
                        if kw.get("headers", {}).get("Accept", "").endswith("diff") else real(path, token, **kw))
    assert m.review_and_merge("o/r", 1, "tok", ask=never) is False
    assert "Read it whole on GitHub" in capsys.readouterr().out


def test_merge_pins_the_reviewed_head_commit(monkeypatch):
    sent = []
    setup(monkeypatch, OK)
    real = m.gh

    def spy(path, token, **kw):
        if path.endswith("/merge"):
            sent.append(kw["json"])
        return real(path, token, **kw)
    monkeypatch.setattr(m, "gh", spy)
    assert m.review_and_merge("o/r", 1, "tok", ask=lambda p: "y") is True
    assert sent == [{"merge_method": "merge", "sha": "abc"}]


def test_there_is_no_auto_merge_anywhere_in_the_agents():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "agents"
    text = " ".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))
    assert "enablePullRequestAutoMerge" not in text and "--auto-merge" not in text


def test_console_is_switched_to_utf8(monkeypatch):
    seen = []
    import types
    fake = types.SimpleNamespace(reconfigure=lambda **kw: seen.append(kw))
    monkeypatch.setattr(m.sys, "stdout", fake)
    monkeypatch.setattr(m.sys, "stderr", fake)
    m.utf8_console()
    assert seen == [{"encoding": "utf-8", "errors": "replace"}] * 2
