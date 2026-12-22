import json, os
import pytest
from agents import review_eval as ev

CASES = os.path.join(os.path.dirname(__file__), "fixtures", "review_eval", "cases.json")


def result(verdict):
    return {"verdict": verdict, "summary": "s", "comments": []}


def test_fixture_has_labelled_bug_and_clean_cases_with_unique_ids():
    cases = ev.load(CASES)
    assert {c["label"] for c in cases} == {"bug", "clean"}
    assert len({c["id"] for c in cases}) == len(cases) >= 8
    assert all(c["diff"].startswith("diff --git") and c["files"] for c in cases)


def test_a_perfect_reviewer_passes_the_gate():
    cases = ev.load(CASES)
    report = ev.run(cases, lambda c: result("REQUEST_CHANGES" if c["label"] == "bug" else "APPROVE"))
    assert report["recall"] == 1.0 and report["false_positive_rate"] == 0.0 and ev.passes(report)


def test_an_approve_everything_reviewer_fails_on_recall():
    report = ev.run(ev.load(CASES), lambda c: result("APPROVE"))
    assert report["recall"] == 0.0 and not ev.passes(report)


def test_a_flag_everything_reviewer_fails_on_false_positives():
    report = ev.run(ev.load(CASES), lambda c: result("REQUEST_CHANGES"))
    assert report["recall"] == 1.0 and report["false_positive_rate"] == 1.0 and not ev.passes(report)


def test_escalating_a_bug_counts_as_caught_but_escalating_clean_is_not_a_false_positive():
    report = ev.run(ev.load(CASES), lambda c: result("ESCALATE"))
    assert report["recall"] == 1.0 and report["false_positive_rate"] == 0.0 and report["clean_escalated"] > 0


def test_a_model_error_counts_as_a_miss_not_a_crash():
    def boom(c):
        raise RuntimeError("api down")
    report = ev.run(ev.load(CASES), boom)
    assert report["errors"] == len(ev.load(CASES)) and not ev.passes(report)


def test_the_report_has_counts_and_per_case_verdicts_but_no_diff_text():
    report = ev.run(ev.load(CASES), lambda c: result("APPROVE"))
    assert report["cases"] == len(ev.load(CASES)) and report["results"][0].keys() == {"id", "label", "verdict"}
    assert "diff --git" not in json.dumps(report)


def test_max_cases_bounds_the_run():
    seen = []
    ev.run(ev.load(CASES), lambda c: seen.append(c["id"]) or result("APPROVE"), max_cases=3)
    assert len(seen) == 3


def test_main_refuses_without_an_api_key_and_never_calls_the_model(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert ev.main([]) == 2 and "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_main_runs_and_exits_by_the_gate(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only")
    monkeypatch.setattr(ev, "ask", lambda c: result("REQUEST_CHANGES" if c["label"] == "bug" else "APPROVE"))
    assert ev.main([]) == 0 and "recall 1.00" in capsys.readouterr().out
    monkeypatch.setattr(ev, "ask", lambda c: result("APPROVE"))
    assert ev.main([]) == 1
