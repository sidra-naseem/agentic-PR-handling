# Cache Management: an agentic pull-request testbed

A small multi-tenant API and web UI for managing flight-search cache routes per customer. It runs as a Flask app
over SQLite locally and as a Cloudflare Worker over D1 in production. The app is real and in use; its main purpose
is to be the testbed for an **AI pull-request workflow**: one agent writes changes, another reviews them, plain code
enforces the rules, and a human merges every PR.

## How the agent workflow works

```
task ──> implementer (headless Claude Code, local)      reviewer (GitHub Actions, Claude Haiku)
          │ own branch agent/<slug>                        │ runs the BASE branch's script, never the PR's
          │ tools: edit files, run the check commands      │ code decides first: protected paths, size,
          │ no tokens in its environment                   │   file count, diff window, auth-sensitive lines
          │ pre-commit scan: writable paths, secrets,      │ model judges only a diff it can read whole
          │   data files, real customer names              │ structured verdict: APPROVE / REQUEST_CHANGES /
          ▼ tests + smoke pass, then a draft PR ──────────>│   ESCALATE; unparseable output => ESCALATE
                                                           ▼
                           human reads the whole diff and merges (no auto-merge)
```

- **Code decides what code can decide.** Protected paths (workflows, agent code, auth, schema, migrations, the
  gate files themselves), size limits and missing tests are checked before any model call. The model never sees a
  truncated diff: a diff longer than its window is escalated.
- **PR text is untrusted.** Title, body and diff are wrapped in per-run random tags and stripped of invisible
  characters, so a PR cannot forge the "facts computed by code" block or hide instructions.
- **Cost is capped in code.** The reviewer has a daily and a monthly run cap that fails closed when it cannot be
  read, skips fork PRs (no key), and writes its token usage into every review. The implementer has a per-run and a
  daily dollar budget with a local ledger.
- **Kill switch:** repository variable `AGENTS_ENABLED=false` stops both agents.
- **The reviewer is measured.** `agents/review_eval.py` scores it on a hash-pinned set of synthetic bug and
  near-miss diffs, including prompt-injection attacks. It has a dev/test split, repeated runs and 95% Wilson
  intervals. The gate also fails a reviewer that simply escalates everything.
- **Two reviews must agree.** The eval showed that the same prompt and model can flip a verdict between runs, so
  every PR is reviewed twice; if the two verdicts differ, the PR is escalated to a human instead of being approved.

## Security features

| Area | What is in place |
|---|---|
| Accounts | scrypt (Flask) / PBKDF2-SHA256 (Worker) hashing, invite-only signup, one-time reset tokens stored as hashes |
| Sessions | HttpOnly, Secure, SameSite cookies; the user is re-read on every request; logout and password change end every session |
| Isolation | a customer user reaches only their own customer's rows; foreign ids answer 404; tested with user B on user A's ids |
| Abuse | edge rate limit per IP, login lockout (per IP, and per email across IPs), write rate limit per user, body and field size limits, row quota per customer |
| Web | CSP, HSTS, frame-ancestors, nosniff, Origin check on writes, HTML escaping, CSV formula neutralising |
| Data | parameterised SQL only (enforced by a lint rule), NFKC and hidden-character rule on stored text, audit rows for every data change |
| Ops | versioned, reversible migrations; backups with a restore check; request ids; JSON errors without internals |

## CI gates

Every PR runs ruff, with security rules and a custom check against SQL built from values. It also runs pip-audit, gitleaks (pinned release, checksum verified), pytest with an 85% coverage floor, a smoke test, the Worker's node tests, and CodeQL. Every GitHub Action is pinned to a commit SHA.

## Run it locally

```
python -m pip install -r requirements.txt -r requirements-dev.txt
set SECRET_KEY=<any long random string>          # PowerShell: $env:SECRET_KEY = "..."
python seed.py                                   # fresh clone only: made-up demo data in cache_data.db
python scripts/make_admin.py <email>             # asks for a password
python app.py                                    # http://127.0.0.1:5000
```

Checks: `python -m pytest -q` and `node --test tests/worker`.
Agent run: `python -m agents.run "<task>" --push`, then `python -m agents.merge <pr>`.

## Layout

```
app.py, auth.py      Flask routes and auth logic, versioned migrations
textsafe.py          NFKC + hidden-character rule (mirrored in worker/textsafe.js)
static/              UI (plain HTML, CSS, JS; no build step)
worker/              Cloudflare Worker, D1 schema, numbered migrations and rollbacks
agents/              implementer runner, reviewer, merge helper, reviewer evaluation
scripts/             user admin, smoke test, D1 export, backups
tests/               pytest (temporary databases, made-up rows) and node tests with a fake D1
AGENTS.md            the rules both agents follow
```

## Deliberate limits

Some faults are kept on purpose as test material for the agents (for example comma-separated fields and duplicate
rows). They are listed in `AGENTS.md`. Real customer data never enters the repository; tests use made-up rows.
