import os
from agents.review import PROTECTED

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "CODEOWNERS")


def rules():
    with open(PATH, encoding="utf-8") as f:
        lines = [l.split() for l in f.read().splitlines() if l.strip() and not l.startswith("#")]
    return {parts[0].lstrip("/").rstrip("*"): parts[1:] for parts in lines}


def test_every_protected_prefix_has_a_code_owner():
    owned = rules()
    missing = [p for p in PROTECTED if not owned.get(p)]
    assert missing == [], f"add these to .github/CODEOWNERS: {missing}"


def test_owners_are_github_handles():
    assert all(o.startswith("@") for owners in rules().values() for o in owners)
