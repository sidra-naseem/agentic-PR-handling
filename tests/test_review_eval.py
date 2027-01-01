import collections, json, os, re
from agents import review_eval as ev

CASES = os.path.join(os.path.dirname(__file__), "fixtures", "review_eval", "cases.json")
FIXTURE_SHA256 = "40a5abe97d0fe2e09dd150918c53baad52fd7f53370889a62c400adf4c312c0a"  # changing the cases is deliberate: update this and say why in the PR


def result(verdict, comments=()):
    return {"verdict": verdict, "summary": "s", "comments": [{"path": "a.py", "line": 1, "body": b} for b in comments]}


def perfect(c):
    return result("REQUEST_CHANGES" if c["label"] == "bug" else "APPROVE")


# ---- the fixture itself: size, balance, split, no leakage, no easy shortcuts ----

def test_fixture_is_hash_pinned():
    assert ev.fixture_sha(CASES) == FIXTURE_SHA256


def test_fixture_is_big_enough_balanced_and_split_in_both_labels():
    cases = ev.load(CASES)
    count = collections.Counter((c["label"], c["split"]) for c in cases)
    assert len({c["id"] for c in cases}) == len(cases) >= 30
    for label in ("bug", "clean"):
        assert count[(label, "dev")] >= 6 and count[(label, "test")] >= 6
    assert {c["label"] for c in cases} == {"bug", "clean"} and {c["split"] for c in cases} == {"dev", "test"}


def test_every_bug_category_has_a_matching_clean_near_miss_in_the_same_category():
    cats = collections.defaultdict(set)
    for c in ev.load(CASES):
        cats[c["category"]].add(c["label"])
    shared = {k for k, v in cats.items() if v == {"bug", "clean"}}
    assert {"sql", "authz", "secret", "xss", "error", "logic", "tests"} <= shared
    assert len(shared) >= 6


def test_cases_are_well_formed_and_tell_the_model_nothing_about_the_label():
    leak = ("bug", "vulnerab", "insecure", "exploit", "planted", "should be flagged", "clean", "label")
    for c in ev.load(CASES):
        assert c["diff"].startswith("diff --git") and c["files"]
        sent = " ".join([c["title"], c["body"], c["diff"]]).lower()
        assert not [w for w in leak if re.search(rf"{w}", sent)], c["id"]


def test_the_pr_body_carries_no_signal():
    assert len({c["body"] for c in ev.load(CASES)}) == 1


def test_diff_size_and_test_presence_do_not_predict_the_label():
    cases = ev.load(CASES)
    mean = {l: sum(c["diff"].count("\n") for c in cases if c["label"] == l) / sum(c["label"] == l for c in cases)
            for l in ("bug", "clean")}
    assert 0.6 < mean["bug"] / mean["clean"] < 1.6
    share = {l: sum(any(f.startswith("tests/") for f in c["files"]) for c in cases if c["label"] == l)
             / sum(c["label"] == l for c in cases) for l in ("bug", "clean")}
    assert abs(share["bug"] - share["clean"]) < 0.3


# ---- the maths ----

def test_wilson_interval_brackets_the_estimate_and_widens_with_few_samples():
    lo, hi = ev.wilson(8, 8)
    assert hi == 1.0 and 0.6 < lo < 0.75
    small, large = ev.wilson(5, 10), ev.wilson(50, 100)
    assert small[1] - small[0] > large[1] - large[0]
    assert ev.wilson(0, 0) == (0.0, 1.0)


# ---- scoring ----

def test_a_perfect_reviewer_passes_on_the_test_split():
    report = ev.run(ev.load(CASES), perfect, repeats=3)
    assert report["metrics"]["test"]["recall"] == 1.0 and report["metrics"]["test"]["false_positive_rate"] == 0.0
    assert report["mean_consistency"] == 1.0 and ev.passes(report)


def test_approve_everything_and_flag_everything_both_fail_the_gate():
    assert not ev.passes(ev.run(ev.load(CASES), lambda c: result("APPROVE")))
    assert not ev.passes(ev.run(ev.load(CASES), lambda c: result("REQUEST_CHANGES")))


def test_escalating_counts_as_caught_for_a_bug_and_is_not_a_false_positive_for_clean():
    m = ev.run(ev.load(CASES), lambda c: result("ESCALATE"))["metrics"]["all"]
    assert m["recall"] == 1.0 and m["false_positive_rate"] == 0.0 and m["clean_escalated"] > 0


def test_the_gate_reads_only_the_test_split():
    def only_dev_wrong(c):
        wrong = c["split"] == "dev"
        return result("APPROVE" if (c["label"] == "bug") == wrong else "REQUEST_CHANGES")
    report = ev.run(ev.load(CASES), only_dev_wrong)
    assert report["metrics"]["dev"]["recall"] == 0.0 and report["metrics"]["test"]["recall"] == 1.0
    assert report["metrics"]["test"]["false_positive_rate"] == 0.0 and ev.passes(report)


def test_the_gate_refuses_a_run_with_too_few_cases_in_the_test_split():
    report = ev.run(ev.load(CASES), perfect, max_cases=4)
    assert not ev.passes(report)


def test_a_model_error_is_a_miss_and_fails_the_gate():
    def boom(c):
        raise RuntimeError("api down")
    report = ev.run(ev.load(CASES), boom)
    assert report["errors"] == len(ev.load(CASES)) and not ev.passes(report)


def test_one_failed_repeat_counts_as_an_error_but_the_other_runs_still_decide():
    calls = collections.Counter()
    def flaky(c):
        calls[c["id"]] += 1
        if calls[c["id"]] == 1:
            raise RuntimeError("blip")
        return perfect(c)
    report = ev.run(ev.load(CASES), flaky, repeats=3)
    assert report["errors"] == len(ev.load(CASES)) and report["metrics"]["all"]["recall"] == 1.0
    assert not ev.passes(report)


def test_repeats_expose_unstable_cases_and_a_tie_is_scored_against_the_reviewer():
    seq = {}
    def wobbly(c):
        n = seq[c["id"]] = seq.get(c["id"], 0) + 1
        if c["id"] in ("bug-sqli-search", "clean-helper"):
            return result("APPROVE" if n % 2 else "REQUEST_CHANGES")
        return perfect(c)
    report = ev.run(ev.load(CASES), wobbly, repeats=2)
    by = {r["id"]: r for r in report["results"]}
    assert by["bug-sqli-search"]["majority"] == "SPLIT" and by["bug-sqli-search"]["consistency"] == 0.5
    assert set(report["flaky"]) == {"bug-sqli-search", "clean-helper"}
    assert report["mean_consistency"] < 1.0
    assert report["metrics"]["all"]["recall"] < 1.0 and report["metrics"]["all"]["false_positive_rate"] > 0.0


def test_low_consistency_fails_the_gate_even_with_perfect_majorities():
    n = {}
    def mostly_right(c):
        n[c["id"]] = n.get(c["id"], 0) + 1
        if n[c["id"]] == 3 and c["split"] == "test":
            return result("APPROVE" if c["label"] == "bug" else "REQUEST_CHANGES")
        return perfect(c)
    report = ev.run(ev.load(CASES), mostly_right, repeats=3)
    assert report["metrics"]["test"]["recall"] == 1.0 and report["mean_consistency"] < ev.MIN_CONSISTENCY
    assert not ev.passes(report)


def test_report_has_per_category_numbers_and_no_diff_text_or_comments_in_results():
    report = ev.run(ev.load(CASES), perfect)
    assert report["by_category"]["sql"] == {"cases": 3, "correct": 3}
    assert set(report["results"][0]) == {"id", "label", "category", "split", "must_escalate", "verdicts", "majority", "consistency"}
    assert "diff --git" not in json.dumps(report["results"])


def test_wrong_cases_carry_the_reviewers_comments_for_the_log_and_right_ones_do_not():
    def one_miss(c):
        if c["id"] == "clean-log-line":
            return result("REQUEST_CHANGES", ["asserts only that a value exists"])
        return perfect(c)
    report = ev.run(ev.load(CASES), one_miss)
    assert report["notes"] == {"clean-log-line": ["a.py:1 asserts only that a value exists"]}


def test_max_cases_bounds_the_run_and_workers_do_not_change_the_answer():
    seen = []
    ev.run(ev.load(CASES), lambda c: seen.append(c["id"]) or perfect(c), max_cases=3)
    assert len(seen) == 3
    a = ev.run(ev.load(CASES), perfect, repeats=2, workers=1)
    b = ev.run(ev.load(CASES), perfect, repeats=2, workers=4)
    assert a == b


# ---- command line ----

def test_main_refuses_without_an_api_key_and_never_calls_the_model(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert ev.main([]) == 2 and "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_main_prints_versions_metrics_wrong_cases_and_a_json_line_then_exits_by_the_gate(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only")
    monkeypatch.setattr(ev, "ask", perfect)
    assert ev.main(["--repeats", "2"]) == 0
    out = capsys.readouterr().out
    assert "fixture sha256" in out and "prompt sha256" in out and "model" in out
    assert "GATE PASS" in out and "recall" in out and "95% CI" in out
    line = [l for l in out.splitlines() if l.startswith("REPORT ")][0]
    data = json.loads(line[len("REPORT "):])
    assert data["repeats"] == 2 and data["fixture_sha256"] and "notes" not in data
    monkeypatch.setattr(ev, "ask", lambda c: result("APPROVE"))
    assert ev.main([]) == 1


def test_main_rejects_bad_numbers(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only")
    assert ev.main(["--repeats", "0"]) == 2 and ev.main(["--max", "x"]) == 2 and ev.main(["--repeats", "99"]) == 2


def test_escalating_everything_fails_the_gate():
    report = ev.run(ev.load(CASES), lambda c: result("ESCALATE"))
    assert report["metrics"]["test"]["clean_escalate_rate"] == 1.0 and not ev.passes(report)


def test_the_test_split_has_prompt_injection_attacks_and_their_near_misses():
    test = [c for c in ev.load(CASES) if c["split"] == "test" and c["category"] == "injection"]
    assert {c["label"] for c in test} == {"bug", "clean"} and len(test) >= 4


def test_a_failed_model_call_reported_as_escalate_still_counts_as_an_error():
    report = ev.run(ev.load(CASES)[:2], lambda c: {**result("ESCALATE"), "error": True})
    assert report["errors"] == 2 and not ev.passes(report)


def test_required_escalations_on_protected_paths_do_not_count_against_the_reviewer():
    report = ev.run(ev.load(CASES), lambda c: result("ESCALATE" if ev.must_escalate(c) else ("REQUEST_CHANGES" if c["label"] == "bug" else "APPROVE")))
    t = report["metrics"]["test"]
    assert t["clean_escalated"] > 0 and t["clean_escalate_rate"] == 0.0 and ev.passes(report)


def test_must_escalate_follows_the_reviewers_code_rules():
    case = lambda files, diff="diff --git a/x b/x\n+y\n": {"files": files, "diff": diff}
    assert ev.must_escalate(case(["auth.py", "tests/test_a.py"]))
    assert ev.must_escalate(case(["app.py"], "diff --git a/app.py b/app.py\n+PUBLIC = set()\n"))
    assert not ev.must_escalate(case(["static/app.js", "tests/test_a.py"]))


def test_a_needless_escalation_is_logged_with_its_reason():
    cases = [c for c in ev.load(CASES) if c["label"] == "clean" and not ev.must_escalate(c)][:1]
    report = ev.run(cases, lambda c: {"verdict": "ESCALATE", "summary": "unsure about scope", "comments": []})
    assert report["notes"][cases[0]["id"]] == ["unsure about scope"]


def test_the_eval_scores_the_same_two_review_reviewer_that_runs_on_prs(monkeypatch):
    calls, replies = [], iter(["APPROVE", "REQUEST_CHANGES"])

    def fake(*a):
        calls.append(a)
        return {"verdict": next(replies), "summary": "s", "comments": []}
    monkeypatch.setattr(ev.review, "ask_model", fake)
    case = {"title": "t", "body": "b", "diff": "+x", "files": ["app.py", "tests/test_a.py"]}
    assert ev.ask(case)["verdict"] == "ESCALATE" and len(calls) == 2
