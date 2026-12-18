"""Show a PR in the terminal and merge it if you say yes: python -m agents.merge <pr-number>

Prints the diff, the check results and the reviewer's comments. It only asks when every check passed,
so a PR the reviewer rejected or escalated is never offered for merging here.
"""
import argparse, os, re, subprocess, sys, time
from agents.review import gh

WAIT, STEP, MAX_DIFF_LINES = 180, 10, 300
REQUIRED = {"tests", "agent-review"}
AUTO_MERGE = ("mutation($id:ID!){enablePullRequestAutoMerge(input:{pullRequestId:$id,mergeMethod:MERGE})"
              "{pullRequest{number}}}")


def repo_slug():
    url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True).stdout
    return re.search(r"github\.com[:/](.+?)(\.git)?\s*$", url)[1]


def pr_number(text):
    found = re.search(r"/pull/(\d+)\s*$", text)
    return int(found[1]) if found else None


def checks_state(runs):
    if not runs or any(r["status"] != "completed" for r in runs):
        return "pending"
    return "passed" if all(r["conclusion"] in ("success", "skipped", "neutral") for r in runs) else "failed"


def wait_for_checks(repo, sha, token, wait=WAIT):
    runs = []
    for _ in range(wait // STEP + 1):
        runs = gh(f"/repos/{repo}/commits/{sha}/check-runs", token).json().get("check_runs", [])
        if checks_state(runs) != "pending":
            break
        time.sleep(STEP)
    return checks_state(runs), runs


def required_checks(repo, token):
    rules = gh(f"/repos/{repo}/rules/branches/main", token).json()
    if not isinstance(rules, list):
        return set()
    return {c["context"] for r in rules if r["type"] == "required_status_checks"
            for c in r["parameters"]["required_status_checks"]}


def enable_auto_merge(repo, pr, token):
    """Ask GitHub to merge when the required checks pass. Refuses unless main requires both checks."""
    missing = REQUIRED - required_checks(repo, token)
    if missing:
        return False, f"auto-merge not enabled: main does not require {', '.join(sorted(missing))}"
    node = gh(f"/repos/{repo}/pulls/{pr}", token).json()["node_id"]
    resp = gh("/graphql", token, method="POST", json={"query": AUTO_MERGE, "variables": {"id": node}})
    errors = resp.json().get("errors")
    if resp.status_code != 200 or errors:
        return False, f"auto-merge not enabled: {errors[0]['message'] if errors else resp.status_code}"
    return True, "auto-merge enabled: GitHub merges when tests and agent-review pass"


def sync_main():
    subprocess.run(["git", "checkout", "main"])
    subprocess.run(["git", "pull", "--ff-only"])


def review_and_merge(repo, pr, token, ask=input, wait=WAIT):
    info = gh(f"/repos/{repo}/pulls/{pr}", token).json()
    diff = gh(f"/repos/{repo}/pulls/{pr}", token, headers={"Accept": "application/vnd.github.diff"}).text
    lines = diff.splitlines()
    print(f"\n=== PR #{pr}: {info['title']} ===\n" + "\n".join(lines[:MAX_DIFF_LINES]))
    if len(lines) > MAX_DIFF_LINES:
        print(f"... {len(lines) - MAX_DIFF_LINES} more lines (see the PR on GitHub)")
    print(f"\nWaiting up to {wait}s for checks ...")
    state, runs = wait_for_checks(repo, info["head"]["sha"], token, wait)
    for r in runs:
        print(f"  {r['name']}: {r['conclusion'] or r['status']}")
    for rv in gh(f"/repos/{repo}/pulls/{pr}/reviews", token).json():
        if rv.get("body"):
            print(f"\n--- reviewer ({rv['state']}) ---\n{rv['body']}")
    if state != "passed":
        print(f"\nNot merging: checks {state}. Decide on GitHub.")
        return False
    try:
        answer = ask("\nAll checks passed. Merge into main? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "y":
        print("Left open.")
        return False
    resp = gh(f"/repos/{repo}/pulls/{pr}/merge", token, method="PUT", json={"merge_method": "merge"})
    if resp.status_code != 200:
        print(f"Merge failed: {resp.json().get('message', resp.status_code)}")
        return False
    print("Merged.")
    sync_main()
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pr", type=int)
    pr = ap.parse_args(argv).pr
    token = os.environ.get("GH_TOKEN") or sys.exit("set GH_TOKEN")
    sys.exit(0 if review_and_merge(repo_slug(), pr, token) else 1)


if __name__ == "__main__":
    main()
