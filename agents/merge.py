"""Show a PR in the terminal and merge it if you say yes: python -m agents.merge <pr-number>

Prints the whole diff, the check results and the reviewer's comments. It only asks when both required checks
succeeded (a skipped check is not a pass) and the whole diff fits on screen, so a PR the reviewer rejected or
escalated, a draft, or a diff too big to read here is never offered for merging. There is no auto-merge (ADR-021).
"""
import argparse, os, re, subprocess, sys, time
from agents.review import gh

WAIT, STEP, MAX_DIFF_LINES = 180, 10, 600
REQUIRED = ("tests", "agent-review")


def utf8_console():
    """Windows consoles default to cp1252, which cannot print ✎ or 🗑 from a diff."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def repo_slug():
    url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True).stdout
    return re.search(r"github\.com[:/](.+?)(\.git)?\s*$", url)[1]


def pr_number(text):
    found = re.search(r"/pull/(\d+)\s*$", text)
    return int(found[1]) if found else None


def checks_state(runs):
    """passed only when every run finished well and each required check ran and succeeded."""
    if not runs or any(r["status"] != "completed" for r in runs):
        return "pending"
    if not all(r["conclusion"] in ("success", "skipped", "neutral") for r in runs):
        return "failed"
    done = {r["name"] for r in runs if r["conclusion"] == "success"}
    return "passed" if all(name in done for name in REQUIRED) else "failed"


def wait_for_checks(repo, sha, token, wait=WAIT):
    runs = []
    for _ in range(wait // STEP + 1):
        runs = gh(f"/repos/{repo}/commits/{sha}/check-runs", token).json().get("check_runs", [])
        if checks_state(runs) != "pending":
            break
        time.sleep(STEP)
    return checks_state(runs), runs


def sync_main():
    subprocess.run(["git", "checkout", "main"])
    subprocess.run(["git", "pull", "--ff-only"])


def review_and_merge(repo, pr, token, ask=input, wait=WAIT):
    info = gh(f"/repos/{repo}/pulls/{pr}", token).json()
    diff = gh(f"/repos/{repo}/pulls/{pr}", token, headers={"Accept": "application/vnd.github.diff"}).text
    lines = diff.splitlines()
    print(f"\n=== PR #{pr}: {info['title']} ===\n" + "\n".join(lines[:MAX_DIFF_LINES]))
    if info.get("draft"):
        print("\nNot merging: the PR is a draft. Mark it ready for review first.")
        return False
    if len(lines) > MAX_DIFF_LINES:
        print(f"\nNot merging here: the diff has {len(lines)} lines, more than fit ({MAX_DIFF_LINES}). "
              "Read it whole on GitHub and decide there.")
        return False
    print(f"\nWaiting up to {wait}s for checks ...")
    state, runs = wait_for_checks(repo, info["head"]["sha"], token, wait)
    for r in runs:
        print(f"  {r['name']}: {r['conclusion'] or r['status']}")
    for rv in gh(f"/repos/{repo}/pulls/{pr}/reviews", token).json():
        if rv.get("body"):
            print(f"\n--- reviewer ({rv['state']}) ---\n{rv['body']}")
    if state != "passed":
        print(f"\nNot merging: checks {state} (needs {' and '.join(REQUIRED)} to succeed). Decide on GitHub.")
        return False
    try:
        answer = ask("\nAll checks passed and you have seen the whole diff. Merge into main? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "y":
        print("Left open.")
        return False
    resp = gh(f"/repos/{repo}/pulls/{pr}/merge", token, method="PUT",
              json={"merge_method": "merge", "sha": info["head"]["sha"]})
    if resp.status_code != 200:
        print(f"Merge failed: {resp.json().get('message', resp.status_code)}")
        return False
    print("Merged.")
    sync_main()
    return True


def main(argv=None):
    utf8_console()
    ap = argparse.ArgumentParser()
    ap.add_argument("pr", type=int)
    pr = ap.parse_args(argv).pr
    token = os.environ.get("GH_TOKEN") or sys.exit("set GH_TOKEN")
    sys.exit(0 if review_and_merge(repo_slug(), pr, token) else 1)


if __name__ == "__main__":
    main()
