# GitHub settings for the agent workflow

Repo: `sidra-naseem/agentic-PR-handling` (public). Settings below are what is configured today; read from the API on 2026-12-18 unless marked "to do".

## Repository (Settings -> General)
| Setting | Value | Why |
|---|---|---|
| Allow auto-merge | on | lets GitHub merge a PR once required checks pass |
| Automatically delete head branches | on | removes `agent/*` branches after merge |

## Ruleset `protect-main` (Settings -> Rules -> Rulesets)
- Target: default branch (`~DEFAULT_BRANCH`). Enforcement: active.
- Rules on today: restrict deletions, block force pushes (non-fast-forward), require a pull request (0 approvals, merge/squash/rebase allowed).
- Bypass: repository role Admin, always. Needed because `agent-review` fails on purpose for PRs touching `.github/`, `agents/` or `AGENTS.md`; the owner merges those by hand.
- **To do:** tick "Require status checks to pass" in the ruleset. Only then does the "Add checks" button appear. Add `tests` and `agent-review` (type the names if the list is empty; they must have run on a PR before). Tick "Require branches to be up to date before merging".

## Workflows (`.github/workflows/`)
| File | Check name | Purpose | Permissions |
|---|---|---|---|
| `review.yml` | `agent-review` | model review of the PR; fails unless APPROVE; runs the base branch's `agents/review.py` | `pull-requests: write`, `contents: read` |
| `tests.yml` | `tests` | `pytest`, `scripts/smoke.py`, Worker node tests | `contents: read`, no secrets |

## Secrets and variables (Settings -> Secrets and variables -> Actions)
- Secret `ANTHROPIC_API_KEY`: used only by `review.yml`. Needs API credits.
- Variable `AGENTS_ENABLED`: set to `false` to stop all agents (kill switch). Unset = enabled.
- `GITHUB_TOKEN` is provided by GitHub per run.

## Local token
`GH_TOKEN` is read from the environment by `agents/run.py` and `agents/merge.py` (fine-grained: Pull requests and Contents read/write). Never commit it. It cannot read branch protection (403); the ruleset above was read with it anyway through the rulesets API.

## Actions workflow permissions (Settings -> Actions -> General)
Only needed if the merge step moves into a workflow: read and write permissions, and "Allow GitHub Actions to create and approve pull requests". Not needed for the current plan (auto-merge is enabled from `agents/run.py`).

## How a PR flows
1. `python -m agents.run "<task>" --push` opens a PR from `agent/<slug>`.
2. `tests` and `agent-review` run. The reviewer only approves small, non-protected changes with tests.
3. Both green: GitHub merges (once auto-merge is wired in). Otherwise a human decides.
