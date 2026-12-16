"""Reviewer (local): python -m agents.review <pr-number>

Plain code decides what it can (size, protected paths, missing tests); the model only judges the diff.
The model is headless Claude Code with the `reviewer` agent (.claude/agents/reviewer.md), so it uses
your plan limit, not API credits. Exit code 0 = APPROVE, 1 = anything else.
"""
import argparse, glob, json, os, re, shutil, subprocess, sys
import requests

MAX_LINES = 150
MAX_DIFF_CHARS = 60_000
PROTECTED = (".github/", ".claude/", "AGENTS.md", "agents/")
CODE_EXT = (".py", ".js")
VERDICTS = ("APPROVE", "REQUEST_CHANGES", "ESCALATE")


def precheck(files, changed_lines, draft):
    """Return (verdict, reason) if code can decide without the model, else None."""
    if draft:
        return "SKIP", "Draft PR: not reviewed."
    names = [f["filename"] for f in files]
    if not names:
        return "ESCALATE", "Empty diff."
    if any(n.startswith(PROTECTED) for n in names):
        return "ESCALATE", "Touches a protected path (.github/, .claude/, AGENTS.md, agents/). A human must review."
    if changed_lines > MAX_LINES:
        return "ESCALATE", f"Diff has {changed_lines} changed lines (limit {MAX_LINES})."
    if all(n.endswith(".md") for n in names):
        return "APPROVE", "Docs-only change."
    return None


def needs_tests(files):
    names = [f["filename"] for f in files]
    code = [n for n in names if n.endswith(CODE_EXT) and not n.startswith("tests/")]
    return bool(code) and not any(n.startswith("tests/") for n in names)


def claude_bin():
    found = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if found:
        return found
    pattern = os.path.expanduser("~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude*")
    hits = sorted(glob.glob(pattern))
    return hits[-1] if hits else sys.exit("claude CLI not found; set CLAUDE_BIN")


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()


def current_branch():
    return git("rev-parse", "--abbrev-ref", "HEAD")


def repo_slug():
    return re.search(r"github\.com[:/](.+?)(\.git)?$", git("remote", "get-url", "origin"))[1]


def build_cmd():
    """No tools at all: the diff arrives on stdin, so the model cannot read or run anything."""
    return [claude_bin(), "-p", "--agent", "reviewer", "--output-format", "json", "--tools", "",
            "--max-budget-usd", "0.5", "--no-session-persistence"]


def ask_model(title, body, diff, timeout=300):
    prompt = f"<pr>\nTitle: {title}\nBody: {body}\n</pr>\n<diff>\n{diff[:MAX_DIFF_CHARS]}\n</diff>"
    try:
        out = subprocess.run(build_cmd(), input=prompt, capture_output=True, text=True, timeout=timeout)
        data = json.loads(out.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return parse("")
    print(f"cost ${data.get('total_cost_usd', 0):.2f}")
    return parse(str(data.get("result", "")))


def parse(text):
    """Model output is untrusted: anything unexpected becomes ESCALATE."""
    try:
        data = json.loads(text[text.find("{"):text.rfind("}") + 1])
        assert data["verdict"] in VERDICTS
        return {"verdict": data["verdict"], "summary": str(data["summary"]),
                "comments": list(data["comments"])[:10]}
    except (ValueError, KeyError, TypeError, AssertionError):
        return {"verdict": "ESCALATE", "summary": "Unparseable model output.", "comments": []}


def final_verdict(result, files):
    if result["verdict"] == "APPROVE" and needs_tests(files):
        return {**result, "verdict": "ESCALATE", "summary": "Code changed without tests. " + result["summary"]}
    return result


def render(result):
    lines = [f"**Agent review: {result['verdict']}**", "", result["summary"]]
    lines += [f"- `{c['path']}:{c['line']}` {c['body']}" for c in result["comments"]]
    return "\n".join(lines)


def gh(path, token, **kw):
    kw.setdefault("headers", {}).update({"Authorization": f"Bearer {token}"})
    return requests.request(kw.pop("method", "GET"), f"https://api.github.com{path}", timeout=30, **kw)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pr", type=int)
    pr = ap.parse_args(argv).pr
    if os.environ.get("AGENTS_ENABLED") == "false":
        sys.exit("agents disabled (AGENTS_ENABLED=false)")
    if current_branch() != "main":
        sys.exit("run the reviewer from main: it reads its instructions from your checkout")
    token = os.environ.get("GH_TOKEN") or sys.exit("set GH_TOKEN")
    repo = repo_slug()
    info = gh(f"/repos/{repo}/pulls/{pr}", token).json()
    files = gh(f"/repos/{repo}/pulls/{pr}/files?per_page=100", token).json()
    lines = info["additions"] + info["deletions"]
    result = precheck(files, lines, info["draft"])
    if result is None:
        diff = gh(f"/repos/{repo}/pulls/{pr}", token, headers={"Accept": "application/vnd.github.diff"}).text
        result = final_verdict(ask_model(info["title"], info["body"] or "", diff), files)
    else:
        result = {"verdict": result[0], "summary": result[1], "comments": []}
    print(render(result))
    if result["verdict"] == "SKIP":
        return 0
    event = {"APPROVE": "APPROVE", "REQUEST_CHANGES": "REQUEST_CHANGES"}.get(result["verdict"], "COMMENT")
    body = {"body": render(result), "event": event, "commit_id": info["head"]["sha"]}
    resp = gh(f"/repos/{repo}/pulls/{pr}/reviews", token, method="POST", json=body)
    if resp.status_code == 422 and event != "COMMENT":  # e.g. approving own PR is not allowed
        body["event"] = "COMMENT"
        gh(f"/repos/{repo}/pulls/{pr}/reviews", token, method="POST", json=body)
    return 0 if result["verdict"] == "APPROVE" else 1


if __name__ == "__main__":
    sys.exit(main())
