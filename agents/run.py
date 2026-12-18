"""Implementer runner (local): python -m agents.run "make the header green" [--push].

Plain code does branching, checks, commit, push and the PR. Claude only edits code and tests.
It runs headless Claude Code, so it uses your plan limit; --budget caps each run.
"""
import argparse, datetime, glob, json, os, re, shutil, subprocess, sys
import requests
from agents.merge import enable_auto_merge, pr_number, repo_slug, review_and_merge
from agents.review import MAX_LINES, PROTECTED, counted_lines, needs_tests

LEDGER = ".agent/ledger.jsonl"
DAILY_CAP = float(os.environ.get("AGENT_DAILY_USD", "5"))
TOOLS = "Read Edit Write Glob Grep Bash(python *) Bash(pytest *) Bash(node *)"
DENY = "Bash(git *) WebFetch WebSearch"
RULES = (
    "Follow AGENTS.md. Work only on this task. Write the failing test first, then the smallest change. "
    "Run `python -m pytest -q` and `python scripts/smoke.py` until both pass. "
    "If tests/worker/ has JavaScript tests, also run `node --test tests/worker` until it passes. "
    "Do not use git: the runner commits. Do not touch .github/, agents/, AGENTS.md or CLAUDE.md."
)


def sh(*cmd, check=True):
    out = subprocess.run(cmd, capture_output=True, text=True)
    if check and out.returncode:
        sys.exit(f"command failed: {' '.join(cmd)}\n{out.stdout}{out.stderr}")
    return out


def slug(task):
    return "agent/" + re.sub(r"[^a-z0-9]+", "-", task.lower()).strip("-")[:40]


def claude_bin():
    found = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if found:
        return found
    pattern = os.path.expanduser("~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude*")
    hits = sorted(glob.glob(pattern))
    return hits[-1] if hits else sys.exit("claude CLI not found; set CLAUDE_BIN")


def spent_today(path=LEDGER):
    if not os.path.exists(path):
        return 0.0
    today = datetime.date.today().isoformat()
    rows = [json.loads(line) for line in open(path)]
    return sum(r["cost"] for r in rows if r["date"] == today)


def log_run(task, branch, cost, outcome, path=LEDGER):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    row = dict(date=datetime.date.today().isoformat(), task=task, branch=branch, cost=cost, outcome=outcome)
    open(path, "a").write(json.dumps(row) + "\n")


def build_cmd(task, budget):
    return [claude_bin(), "-p", f"{task}\n\n{RULES}", "--output-format", "json",
            "--permission-mode", "acceptEdits", "--allowedTools", TOOLS, "--disallowedTools", DENY,
            "--max-budget-usd", str(budget), "--no-session-persistence"]


def changed_files():
    sh("git", "add", "-A")
    return sh("git", "diff", "--cached", "--name-only").stdout.split()


def numstat_lines(out):
    rows = [row.split("\t") for row in out.split("\n") if row]
    return counted_lines([{"filename": n, "additions": int(a), "deletions": int(d)}
                          for a, d, n in rows if a.isdigit() and d.isdigit()])


def violations(names, lines):
    bad = []
    if not names:
        bad.append("no changes were made")
    if any(n.startswith(PROTECTED + ("CLAUDE.md",)) for n in names):
        bad.append("protected path touched")
    if lines > MAX_LINES:
        bad.append(f"diff too large ({lines} > {MAX_LINES} lines)")
    if needs_tests([{"filename": n} for n in names]):
        bad.append("code changed without tests")
    return bad


def js_tests():
    return bool(glob.glob("tests/worker/*.test.js"))


def checks():
    py = sys.executable
    tests = subprocess.run([py, "-m", "pytest", "-q"], capture_output=True, text=True)
    smoke = subprocess.run([py, "scripts/smoke.py"], capture_output=True, text=True)
    node = subprocess.run(["node", "--test", "tests/worker"], capture_output=True, text=True) if js_tests() else None
    ok = tests.returncode == 0 and smoke.returncode == 0 and (node is None or node.returncode == 0)
    line = tests.stdout.strip().splitlines()[-1] if tests.stdout.strip() else "no test output"
    if node:
        line += "; node tests " + ("passed" if node.returncode == 0 else "failed")
    return ok, line


def open_pr(branch, task, evidence):
    repo = repo_slug()
    token = os.environ.get("GH_TOKEN")
    if not token:
        return f"https://github.com/{repo}/compare/main...{branch}?expand=1  (set GH_TOKEN to auto-open)"
    body = (f"## Task\n{task}\n\n## Tested locally\n- pytest: {evidence}\n- smoke test: passed\n\n"
            "## Cloudflare checklist\n- [ ] Preview deploy\n- [ ] `python scripts/smoke.py <preview-url>`\n"
            "- [ ] Check the changed feature by hand")
    resp = requests.post(f"https://api.github.com/repos/{repo}/pulls", timeout=30,
                         headers={"Authorization": f"Bearer {token}"},
                         json={"title": task[:70], "head": branch, "base": "main", "body": body})
    return resp.json().get("html_url", resp.text)


def auto_merge(task, branch, url):
    number = pr_number(url)
    if not number:
        print("auto-merge skipped: no PR was opened (set GH_TOKEN)")
        return
    ok, msg = enable_auto_merge(repo_slug(), number, os.environ["GH_TOKEN"])
    print(msg)
    log_run(task, branch, 0, "auto-merge enabled" if ok else "auto-merge refused")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--push", action="store_true", help="push the branch and open a PR")
    ap.add_argument("--merge", action="store_true", help="like --push, then show the review and ask to merge")
    ap.add_argument("--auto-merge", action="store_true",
                    help="like --push, then let GitHub merge when tests and agent-review pass")
    ap.add_argument("--budget", type=float, default=1.0, help="max USD for this run")
    ap.add_argument("--timeout", type=int, default=900, help="max seconds")
    args = ap.parse_args()
    if os.environ.get("AGENTS_ENABLED") == "false":
        sys.exit("agents disabled (AGENTS_ENABLED=false)")
    if spent_today() + args.budget > DAILY_CAP:
        sys.exit(f"daily cap ${DAILY_CAP} would be exceeded (spent ${spent_today():.2f})")
    if sh("git", "status", "--porcelain").stdout.strip():
        sys.exit("working tree is not clean: commit or stash first")
    branch = slug(args.task)
    sh("git", "checkout", "main")
    sh("git", "checkout", "-b", branch)
    try:
        out = subprocess.run(build_cmd(args.task, args.budget), capture_output=True, text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        log_run(args.task, branch, 0, "timeout")
        sys.exit(f"timed out; work is on {branch} (uncommitted)")
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = {}
    cost = data.get("total_cost_usd", 0)
    names = changed_files()
    lines = numstat_lines(sh("git", "diff", "--cached", "--numstat").stdout)
    bad = violations(names, lines)
    ok, evidence = checks()
    if not ok:
        bad.append("tests or smoke test failed: " + evidence)
    if bad:
        log_run(args.task, branch, cost, "rejected")
        sys.exit(f"rejected: {'; '.join(bad)}\nwork is staged on {branch}; nothing committed or pushed")
    sh("git", "commit", "-m", f"feat: {args.task[:60]}")
    log_run(args.task, branch, cost, "committed")
    print(f"committed on {branch}; cost ${cost:.2f}; {evidence}")
    if args.push or args.merge or args.auto_merge:
        sh("git", "push", "-u", "origin", branch)
        url = open_pr(branch, args.task, evidence)
        print("PR:", url)
        if args.auto_merge:
            auto_merge(args.task, branch, url)
        if args.merge and pr_number(url):
            review_and_merge(repo_slug(), pr_number(url), os.environ["GH_TOKEN"])


if __name__ == "__main__":
    main()
