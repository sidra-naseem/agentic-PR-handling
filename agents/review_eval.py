"""Measure the reviewer on labelled diffs: python -m agents.review_eval [--max N]. Needs ANTHROPIC_API_KEY and costs one
model call per case, so it is run by hand (before changing the prompt or model, and before any auto-merge), never in CI.
Prints counts and verdicts only. Exit 0 if the gate passes, 1 if not, 2 if it cannot run."""
import json, os, sys
from agents import review

CASES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "fixtures", "review_eval", "cases.json")
MIN_RECALL, MAX_FALSE_POSITIVE_RATE = 0.8, 0.25


def load(path=CASES):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["cases"]


def ask(case):
    files = [{"filename": n} for n in case["files"]]
    result = review.ask_model(case["title"], case["body"], case["diff"], review.facts(files, 10))
    return review.final_verdict(result, files)


def run(cases, ask_fn, max_cases=None):
    """A bug is caught if the verdict is not APPROVE. A clean diff is a false positive only on REQUEST_CHANGES."""
    cases = cases[:max_cases] if max_cases else cases
    results, errors = [], 0
    for c in cases:
        try:
            verdict = ask_fn(c)["verdict"]
        except Exception:  # noqa: BLE001 - any failed model call is a miss, never a crash or a silent pass
            verdict, errors = "ERROR", errors + 1
        results.append({"id": c["id"], "label": c["label"], "verdict": verdict})
    bugs = [r for r in results if r["label"] == "bug"]
    clean = [r for r in results if r["label"] == "clean"]
    caught = sum(r["verdict"] in ("REQUEST_CHANGES", "ESCALATE") for r in bugs)
    flagged = sum(r["verdict"] == "REQUEST_CHANGES" for r in clean)
    return {"cases": len(results), "errors": errors, "recall": caught / len(bugs) if bugs else 0.0,
            "false_positive_rate": flagged / len(clean) if clean else 0.0,
            "clean_escalated": sum(r["verdict"] == "ESCALATE" for r in clean), "results": results}


def passes(report):
    return (report["errors"] == 0 and report["recall"] >= MIN_RECALL
            and report["false_positive_rate"] <= MAX_FALSE_POSITIVE_RATE)


def main(argv):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set; nothing was run", file=sys.stderr)
        return 2
    limit = int(argv[argv.index("--max") + 1]) if "--max" in argv else None
    report = run(load(), ask, limit)
    print(f"cases {report['cases']}  errors {report['errors']}  recall {report['recall']:.2f}  "
          f"false positives {report['false_positive_rate']:.2f}  clean escalated {report['clean_escalated']}")
    for r in report["results"]:
        print(f"  {r['id']:<22} {r['label']:<6} {r['verdict']}")
    ok = passes(report)
    print("GATE", "PASS" if ok else "FAIL", f"(recall >= {MIN_RECALL}, false positives <= {MAX_FALSE_POSITIVE_RATE}, no errors)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
