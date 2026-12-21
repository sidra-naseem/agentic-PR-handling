import pytest
from agents import review as r


def f(*names):
    return [{"filename": n} for n in names]


def test_precheck_draft_skips():
    assert r.precheck(f("app.py"), 5, True)[0] == "SKIP"


def test_precheck_protected_path_escalates():
    assert r.precheck(f(".github/workflows/x.yml"), 5, False)[0] == "ESCALATE"
    assert r.precheck(f("AGENTS.md"), 5, False)[0] == "ESCALATE"


@pytest.mark.parametrize("path", ["auth.py", "worker/auth.js", "worker/auth_schema.sql", "worker/login.js",
                                  "worker/schema.sql", "worker/wrangler.jsonc", "agents/review.py"])
def test_precheck_auth_schema_and_deploy_config_escalate(path):
    verdict, reason = r.precheck(f(path), 3, False)
    assert verdict == "ESCALATE" and "protected" in reason.lower()


@pytest.mark.parametrize("path", ["app.py", "worker/index.js", "worker/seed.sql", "scripts/smoke.py", "authors.py"])
def test_precheck_other_paths_are_not_protected(path):
    assert r.precheck(f(path, "tests/test_x.py"), 3, False) is None


def test_escalation_reason_lists_every_protected_path():
    reason = r.precheck(f("auth.py"), 3, False)[1]
    assert all(p in reason for p in r.PROTECTED)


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
    assert len(out["comments"]) == 3 == r.MAX_COMMENTS


import importlib


def test_default_review_model_is_haiku(monkeypatch):
    monkeypatch.delenv("REVIEW_MODEL", raising=False)
    assert importlib.reload(r).MODEL == "claude-haiku-5-5"


def test_review_model_env_override(monkeypatch):
    monkeypatch.setenv("REVIEW_MODEL", "claude-opus-5-5")
    assert importlib.reload(r).MODEL == "claude-opus-5-5"
    monkeypatch.delenv("REVIEW_MODEL")
    importlib.reload(r)


import datetime


def test_facts_state_size_limit_date_and_files():
    text = r.facts(f("app.py", "tests/t.py"), 123, today=datetime.date(2026, 12, 17))
    assert "2026-12-17" in text and "app.py" in text
    assert f"Changed lines: 123 (limit {r.MAX_LINES}, within the limit)" in text
    assert "Tests changed: yes" in text


def test_facts_flag_over_limit_and_no_tests():
    text = r.facts(f("app.py"), r.MAX_LINES + 1, today=datetime.date(2026, 1, 1))
    assert "over the limit" in text and "Tests changed: no" in text


def test_facts_cap_the_file_list():
    text = r.facts(f(*[f"f{i}.py" for i in range(100)]), 5, today=datetime.date(2026, 1, 1))
    assert "f29.py" in text and "f30.py" not in text and "70 more" in text


def test_user_message_puts_facts_before_the_diff():
    msg = r.user_message("t", "b", "DIFF", "FACTS")
    assert msg.index("<facts>") < msg.index("<diff>") and "FACTS" in msg and "DIFF" in msg


def test_system_prompt_forbids_invented_rules_and_trusts_facts():
    p = r.system_prompt()
    assert "do not invent" in p.lower() and "<facts>" in p


def test_system_prompt_has_the_haiku_guidance():
    p = r.system_prompt()
    for phrase in ("Approve by default", "concrete defect", "only on changed lines", "deliberate faults",
                   "style, naming or hypothetical", "at most 3 comments", "Trust <facts>"):
        assert phrase in p


def test_ask_model_sends_facts_in_the_request(monkeypatch):
    import sys, types
    seen = {}

    class Messages:
        def create(self, **kw):
            seen.update(kw)
            block = types.SimpleNamespace(type="text", text='{"verdict":"APPROVE","summary":"s","comments":[]}')
            return types.SimpleNamespace(content=[block], stop_reason="end_turn",
                                         usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))

    fake = types.SimpleNamespace(Anthropic=lambda: types.SimpleNamespace(messages=Messages()))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    assert r.ask_model("t", "b", "DIFF", "FACTS-123")["verdict"] == "APPROVE"
    content = seen["messages"][0]["content"]
    assert "FACTS-123" in content and "DIFF" in content
    assert "<facts>" in seen["system"]


def rows(*items):
    return [{"filename": n, "additions": a, "deletions": d} for n, a, d in items]


def test_counted_lines_adds_additions_and_deletions_of_code():
    assert r.counted_lines(rows(("app.py", 10, 5), ("static/app.js", 3, 2))) == 20


def test_counted_lines_ignores_tests_docs_and_generated_sql():
    files = rows(("app.py", 10, 0), ("tests/test_a.py", 500, 0), ("AUTH.md", 80, 0),
                 ("worker/schema.sql", 40, 0), ("worker/seed.sql", 40, 0))
    assert r.counted_lines(files) == 10


def test_big_test_file_alone_does_not_escalate():
    files = rows(("app.py", 20, 0), ("tests/test_a.py", 400, 0))
    assert r.precheck(files, r.counted_lines(files), False) is None


def test_limit_is_300_code_lines():
    assert r.MAX_LINES == 300
    assert r.precheck(rows(("app.py", 301, 0)), 301, False)[0] == "ESCALATE"


def test_facts_say_what_is_not_counted():
    assert "not counted" in r.facts(f("app.py"), 5)
