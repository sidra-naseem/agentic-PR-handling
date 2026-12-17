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


import importlib


def test_default_review_model_is_sonnet(monkeypatch):
    monkeypatch.delenv("REVIEW_MODEL", raising=False)
    assert importlib.reload(r).MODEL == "claude-sonnet-5-5"


def test_review_model_env_override(monkeypatch):
    monkeypatch.setenv("REVIEW_MODEL", "claude-opus-5-5")
    assert importlib.reload(r).MODEL == "claude-opus-5-5"
    monkeypatch.delenv("REVIEW_MODEL")
    importlib.reload(r)
