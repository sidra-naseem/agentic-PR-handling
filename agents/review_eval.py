"""Measure the reviewer on labelled diffs: python -m agents.review_eval [--repeats N] [--max N].
Needs ANTHROPIC_API_KEY and costs 2 x repeats x cases model calls (each verdict is two reviews, as on PRs), so it is run by hand (the review-eval workflow), never on
every PR. Prints counts, versions and verdicts, never diff text. Exit 0 if the gate passes, 1 if not, 2 if it cannot run.

What makes the number trustworthy:
- Cases are a hash-pinned fixture, labelled and split into dev (look at it, tune on it) and test (the gate reads only this).
- Every bug category has a clean near-miss, so flagging anything scary does not score.
- Each case runs several times; a case without a strict majority verdict is SPLIT and scored against the reviewer.
- Rates come with 95% Wilson intervals, and the gate refuses a test split that is too small.
- The report records model, prompt hash and fixture hash, so a score belongs to one exact setup.
- A failed model call is an error and fails the gate; it is never counted as an approval."""
import collections, concurrent.futures, hashlib, json, math, os, sys
from agents import review

CASES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "fixtures", "review_eval", "cases.json")
MIN_RECALL, MAX_FALSE_POSITIVE_RATE, MIN_CONSISTENCY, MIN_PER_CLASS = 0.8, 0.25, 0.9, 6
MAX_CLEAN_ESCALATE_RATE = 0.25  # escalating is not a false positive, but a reviewer that escalates everything is useless
# The rate counts only clean cases that do not have to escalate: AGENTS.md requires ESCALATE on protected paths and
# session-guard lines, and the real workflow decides those in code before the model (review.precheck).
MAX_REPEATS, MAX_WORKERS = 5, 4
CAUGHT, FLAGGED = ("REQUEST_CHANGES", "ESCALATE"), ("REQUEST_CHANGES", "SPLIT")


def load(path=CASES):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["cases"]


def fixture_sha(path=CASES):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def must_escalate(case):
    """True when the reviewer's own code rules would escalate this diff (protected path or session-guard lines)."""
    return any(n.startswith(review.PROTECTED) for n in case["files"]) or bool(review.auth_lines(case["diff"]))


def ask(case):
    files = [{"filename": n} for n in case["files"]]
    result = review.ask_twice(case["title"], case["body"], case["diff"], review.facts(files, 10))
    return review.final_verdict(result, files)


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k successes in n trials."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def _once(ask_fn, case):
    try:
        r = ask_fn(case)
        if r.get("error"):  # the call failed: an error, never an escalation that scores as caught
            return "ERROR", []
        texts = [f"{c.get('path')}:{c.get('line')} {c.get('body')}" for c in r.get("comments", [])]
        return r["verdict"], texts or ([r.get("summary", "")] if r["verdict"] == "ESCALATE" else [])
    except Exception:  # noqa: BLE001 - any failed model call is an error, never a crash or a silent approval
        return "ERROR", []


def _majority(verdicts):
    valid = [v for v in verdicts if v != "ERROR"]
    if not valid:
        return "ERROR"
    top, n = collections.Counter(valid).most_common(1)[0]
    return top if n > len(verdicts) / 2 else "SPLIT"


def _metrics(results):
    bugs = [r for r in results if r["label"] == "bug"]
    clean = [r for r in results if r["label"] == "clean"]
    caught = sum(r["majority"] in CAUGHT for r in bugs)
    flagged = sum(r["majority"] in FLAGGED for r in clean)
    return {"bugs": len(bugs), "clean": len(clean),
            "recall": caught / len(bugs) if bugs else 0.0, "recall_ci": wilson(caught, len(bugs)),
            "false_positive_rate": flagged / len(clean) if clean else 0.0, "fpr_ci": wilson(flagged, len(clean)),
            "clean_escalated": sum(r["majority"] == "ESCALATE" for r in clean),
            "clean_escalate_rate": _rate([r for r in clean if not r["must_escalate"]])}


def _rate(free):
    """Share of clean cases that escalated although no rule required it."""
    return sum(r["majority"] == "ESCALATE" for r in free) / len(free) if free else 0.0


def run(cases, ask_fn, repeats=1, max_cases=None, workers=1):
    """Score ask_fn. A bug is caught on a majority verdict other than APPROVE; a clean diff is a false positive on
    REQUEST_CHANGES or a split vote. Results and notes keep the order of the fixture whatever the worker count."""
    cases = cases[:max_cases] if max_cases else cases
    jobs = [(c, i) for c in cases for i in range(repeats)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        outs = list(pool.map(lambda j: _once(ask_fn, j[0]), jobs))
    results, notes, errors = [], {}, 0
    for n, c in enumerate(cases):
        runs = outs[n * repeats:(n + 1) * repeats]
        verdicts = [v for v, _ in runs]
        errors += verdicts.count("ERROR")
        majority = _majority(verdicts)
        share = collections.Counter(verdicts).most_common(1)[0][1] / repeats
        results.append({"id": c["id"], "label": c["label"], "category": c["category"], "split": c["split"],
                        "must_escalate": must_escalate(c),
                        "verdicts": verdicts, "majority": majority, "consistency": share})
        wrong = majority in (FLAGGED if c["label"] == "clean" else ("APPROVE", "ERROR", "SPLIT"))
        needless = c["label"] == "clean" and majority == "ESCALATE" and not must_escalate(c)
        if wrong or needless:
            notes[c["id"]] = [t for _, ts in runs for t in ts][:3]
    cats = collections.defaultdict(lambda: {"cases": 0, "correct": 0})
    for r in results:
        ok = r["majority"] in (CAUGHT if r["label"] == "bug" else ("APPROVE", "ESCALATE"))
        cats[r["category"]]["cases"] += 1
        cats[r["category"]]["correct"] += ok
    return {"cases": len(results), "repeats": repeats, "errors": errors,
            "metrics": {k: _metrics([r for r in results if k == "all" or r["split"] == k]) for k in ("all", "dev", "test")},
            "by_category": dict(cats), "flaky": [r["id"] for r in results if r["consistency"] < 1],
            "mean_consistency": sum(r["consistency"] for r in results) / len(results) if results else 0.0,
            "results": results, "notes": notes}


def passes(report):
    """The gate reads only the held-out test split, and needs enough cases in it, no errors and stable verdicts."""
    t = report["metrics"]["test"]
    return (report["errors"] == 0 and t["bugs"] >= MIN_PER_CLASS and t["clean"] >= MIN_PER_CLASS
            and t["recall"] >= MIN_RECALL and t["false_positive_rate"] <= MAX_FALSE_POSITIVE_RATE
            and t["clean_escalate_rate"] <= MAX_CLEAN_ESCALATE_RATE and report["mean_consistency"] >= MIN_CONSISTENCY)


def _int(argv, flag, default, low, high):
    if flag not in argv:
        return default
    try:
        n = int(argv[argv.index(flag) + 1])
    except (IndexError, ValueError):
        return None
    return n if low <= n <= high else None


def _ci(pair):
    return f"[{pair[0]:.2f}, {pair[1]:.2f}]"


def main(argv):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set; nothing was run", file=sys.stderr)
        return 2
    repeats, limit = _int(argv, "--repeats", 3, 1, MAX_REPEATS), _int(argv, "--max", None, 1, 1000)
    if repeats is None or (limit is None and "--max" in argv):
        print(f"usage: --repeats 1-{MAX_REPEATS}  --max N", file=sys.stderr)
        return 2
    report = run(load(), ask, repeats, limit, MAX_WORKERS)
    report |= {"fixture_sha256": fixture_sha(), "prompt_sha256": hashlib.sha256(review.system_prompt().encode()).hexdigest(),
               "model": review.MODEL}
    print(f"model {report['model']}  fixture sha256 {report['fixture_sha256'][:12]}  prompt sha256 {report['prompt_sha256'][:12]}")
    print(f"cases {report['cases']} x {repeats} runs  errors {report['errors']}  mean consistency {report['mean_consistency']:.2f}")
    for name, m in report["metrics"].items():
        print(f"{name:<5} bugs {m['bugs']:>2} clean {m['clean']:>2}  recall {m['recall']:.2f} 95% CI {_ci(m['recall_ci'])}  "
              f"false positives {m['false_positive_rate']:.2f} 95% CI {_ci(m['fpr_ci'])}  clean escalated {m['clean_escalated']} "
              f"(rate without required ones {m['clean_escalate_rate']:.2f})")
    print("by category:", ", ".join(f"{k} {v['correct']}/{v['cases']}" for k, v in sorted(report["by_category"].items())))
    if report["flaky"]:
        print("unstable across repeats:", ", ".join(report["flaky"]))
    majorities = {r["id"]: r["majority"] for r in report["results"]}
    for cid, comments in report["notes"].items():
        tag = "ESCALATED" if majorities.get(cid) == "ESCALATE" else "WRONG"
        print(f"{tag} {cid}: " + (" | ".join(c[:160] for c in comments) or "(no comments)"))
    ok = passes(report)
    print("GATE", "PASS" if ok else "FAIL",
          f"(test split: recall >= {MIN_RECALL}, false positives <= {MAX_FALSE_POSITIVE_RATE}, "
          f"clean escalated <= {MAX_CLEAN_ESCALATE_RATE}, >= {MIN_PER_CLASS} per class, "
          f"consistency >= {MIN_CONSISTENCY}, no errors)")
    print("REPORT " + json.dumps({k: v for k, v in report.items() if k not in ("notes",)}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
