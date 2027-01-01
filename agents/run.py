"""Implementer runner (local): python -m agents.run "make the header green" [--push] [--ready] [--merge].

Plain code does branching, checks, the pre-commit scans, commit, push and the PR. Claude only edits code and tests.
It runs headless Claude Code, so it uses your plan limit; --budget caps each run. The agent gets no tokens: they are
removed from its environment. PRs open as drafts unless --ready. There is no auto-merge (ADR-021).
"""
import argparse, datetime, glob, hashlib, json, os, re, shutil, sqlite3, subprocess, sys
import requests
from agents.merge import pr_number, repo_slug, review_and_merge, utf8_console
from agents.review import MAX_LINES, PROTECTED, counted_lines, needs_tests

LEDGER = ".agent/ledger.jsonl"
DAILY_CAP = float(os.environ.get("AGENT_DAILY_USD", "5"))
# Only the check commands: a bare `python *` or `node *` would run any code (git, network, reading secrets).
TOOLS = ("Read Edit Write Glob Grep Bash(python -m pytest *) Bash(python scripts/smoke.py) "
         "Bash(node --test tests/worker)")
DENY = "Bash(git *) Bash(curl *) WebFetch WebSearch Read(./.env*) Read(./cache_data.db) Read(./.agent/**)"
SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|_KEY)$|^(GH_|GITHUB_|SMOKE_|CLOUDFLARE_|CF_)", re.I)
KEEP_ENV = {"ANTHROPIC_API_KEY"}  # the agent's own credential, if Claude Code runs on the API
# The only places the implementer may write; anything else is rejected before commit.
WRITABLE = ("app.py", "textsafe.py", "seed.py", "static/", "worker/index.js", "worker/textsafe.js",
            "worker/edgelimit.js", "scripts/", "tests/", "README.md")
MAX_FILE_BYTES = 200_000
SECRET_TEXT = re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
                         r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[baprs]-[A-Za-z0-9-]{10,}")
DATA_FILE = re.compile(r"\.(db|sqlite3?|sql|csv|bak|dump)$", re.I)
RULES = (
    "Follow AGENTS.md. Work only on this task. Write the failing test first, then the smallest change. "
    "Run `python -m pytest -q` and `python scripts/smoke.py` until both pass. "
    "If tests/worker/ has JavaScript tests, also run `node --test tests/worker` until it passes. "
    "Do not use git: the runner commits. Do not touch .github/, agents/, AGENTS.md or CLAUDE.md. "
    "Never read cache_data.db or .env, and never copy real data into any file."
)
TYPES = ("feat", "fix", "test", "docs", "refactor", "chore", "perf", "ci")


def sh(*cmd, check=True):
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and out.returncode:
        sys.exit(f"command failed: {' '.join(cmd)}\n{out.stdout}{out.stderr}")
    return out


def slug(task, now=None):
    """agent/<words>-<MMDDHHMM>: readable, and unique per run."""
    words = re.sub(r"[^a-z0-9]+", "-", task.lower()).strip("-")[:40].strip("-")
    words = words or "task-" + hashlib.sha1(task.encode()).hexdigest()[:8]
    return f"agent/{words}-{(now or datetime.datetime.now()).strftime('%m%d%H%M')}"


def title(task):
    """A Conventional Commit title: the task's own type if it has one, else feat."""
    found = re.match(rf"^({'|'.join(TYPES)})(\([\w-]+\))?!?: ", task)
    return (task if found else f"feat: {task}")[:70]


def agent_env(env=None):
    """The environment the agent runs in: no tokens, passwords or keys (except its own API key, if set)."""
    env = os.environ if env is None else env
    return {k: v for k, v in env.items() if k in KEEP_ENV or not SECRET_ENV.search(k)}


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
    total = 0.0
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            total += row.get("cost", 0) if row.get("date") == today else 0
    return total


def log_run(task, branch, cost, outcome, path=LEDGER):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    row = dict(date=datetime.date.today().isoformat(), task=task, branch=branch, cost=cost, outcome=outcome)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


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
    outside = [n for n in names if not n.startswith(WRITABLE)]
    if outside:
        bad.append(f"outside the writable paths: {', '.join(outside[:5])}")
    if lines > MAX_LINES:
        bad.append(f"diff too large ({lines} > {MAX_LINES} lines)")
    if needs_tests([{"filename": n} for n in names]):
        bad.append("code changed without tests")
    return bad


def customer_names(path="cache_data.db"):
    """Real customer names, read only to be sure none leaves the machine in a commit. Empty if there is no DB."""
    if not os.path.exists(path):
        return []
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute("SELECT CustomerCache FROM Customers") if r[0] and len(r[0]) >= 4]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def leaks(names, read, names_to_hide):
    """Staged files that look like secrets, data dumps or real customer data. read(name) gives the staged text."""
    bad = []
    for n in names:
        if DATA_FILE.search(n) and not n.startswith("tests/"):
            bad.append(f"{n}: data file")
        text = read(n)
        if text is None:
            continue
        if len(text.encode("utf-8", "replace")) > MAX_FILE_BYTES:
            bad.append(f"{n}: larger than {MAX_FILE_BYTES} bytes")
        if SECRET_TEXT.search(text):
            bad.append(f"{n}: looks like a secret")
        hit = next((c for c in names_to_hide if c in text), None)
        if hit:
            bad.append(f"{n}: contains a real customer name")
    return bad


def staged_text(name):
    out = subprocess.run(["git", "show", f":{name}"], capture_output=True)
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def gitleaks_staged():
    """gitleaks on the staged changes when it is installed; None when it is not."""
    exe = shutil.which("gitleaks")
    if not exe:
        return None
    return subprocess.run([exe, "protect", "--staged", "--redact", "--no-banner"], capture_output=True).returncode == 0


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


def agent_error(out):
    """What the CLI said when it failed, so a rejection shows the cause (not only 'no changes were made')."""
    if out.returncode == 0:
        return ""
    tail = (out.stderr or out.stdout or "").strip().splitlines()[-5:]
    return f"claude exited {out.returncode}: " + " | ".join(tail)


def open_pr(branch, task, evidence, draft=True):
    repo = repo_slug()
    token = os.environ.get("GH_TOKEN")
    if not token:
        return f"https://github.com/{repo}/compare/main...{branch}?expand=1  (set GH_TOKEN to auto-open)"
    body = (f"## Task\n{task}\n\n## Tested locally\n- pytest: {evidence}\n- smoke test: passed\n"
            "- pre-commit scans: writable paths, secrets, data files, customer names\n\n"
            "## Cloudflare checklist\n- [ ] Preview deploy\n- [ ] `python scripts/smoke.py <preview-url>`\n"
            "- [ ] Check the changed feature by hand")
    resp = requests.post(f"https://api.github.com/repos/{repo}/pulls", timeout=30,
                         headers={"Authorization": f"Bearer {token}"},
                         json={"title": title(task), "head": branch, "base": "main", "body": body, "draft": draft})
    return resp.json().get("html_url", resp.text)


def main():
    utf8_console()
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--push", action="store_true", help="push the branch and open a draft PR")
    ap.add_argument("--ready", action="store_true", help="like --push, but open the PR ready for review")
    ap.add_argument("--merge", action="store_true", help="like --ready, then show the review and ask to merge")
    ap.add_argument("--budget", type=float, default=1.0, help="max USD for this run")
    ap.add_argument("--timeout", type=int, default=900, help="max seconds")
    args = ap.parse_args()
    if os.environ.get("AGENTS_ENABLED") == "false":
        sys.exit("agents disabled (AGENTS_ENABLED=false)")
    if not 0 < args.budget <= DAILY_CAP or not 0 < args.timeout <= 3600:
        sys.exit(f"--budget must be in (0, {DAILY_CAP}] and --timeout in (0, 3600]")
    if spent_today() + args.budget > DAILY_CAP:
        sys.exit(f"daily cap ${DAILY_CAP} would be exceeded (spent ${spent_today():.2f})")
    if sh("git", "status", "--porcelain").stdout.strip():
        sys.exit("working tree is not clean: commit or stash first")
    branch = slug(args.task)
    sh("git", "checkout", "main")
    sh("git", "pull", "--ff-only")
    sh("git", "checkout", "-b", branch)
    try:
        out = subprocess.run(build_cmd(args.task, args.budget), capture_output=True, text=True, timeout=args.timeout,
                             env=agent_env(), encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        log_run(args.task, branch, args.budget, "timeout (cost logged as the budget, an upper bound)")
        sys.exit(f"timed out; work is on {branch} (uncommitted)")
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = {}
    cost = data.get("total_cost_usd", args.budget)  # unknown cost counts as the whole budget
    names = changed_files()
    lines = numstat_lines(sh("git", "diff", "--cached", "--numstat").stdout)
    bad = ([agent_error(out)] if agent_error(out) else []) + violations(names, lines)
    bad += leaks(names, staged_text, customer_names())
    if gitleaks_staged() is False:
        bad.append("gitleaks found a secret in the staged changes")
    if not bad:
        ok, evidence = checks()
        if not ok:
            bad.append("tests or smoke test failed: " + evidence)
    if bad:
        log_run(args.task, branch, cost, "rejected")
        sys.exit(f"rejected: {'; '.join(bad)}\nwork is staged on {branch}; nothing committed or pushed")
    sh("git", "commit", "-m", title(args.task))
    log_run(args.task, branch, cost, "committed")
    print(f"committed on {branch}; cost ${cost:.2f}; {evidence}")
    if args.push or args.ready or args.merge:
        sh("git", "push", "-u", "origin", branch)
        url = open_pr(branch, args.task, evidence, draft=not (args.ready or args.merge))
        print("PR:", url)
        if args.merge and pr_number(url):
            review_and_merge(repo_slug(), pr_number(url), os.environ["GH_TOKEN"])


if __name__ == "__main__":
    main()
