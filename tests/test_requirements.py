import os, re
import pytest

PIN = re.compile(r"[A-Za-z0-9_.-]+==\d+(\.\d+)*")
PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements.txt")


def unpinned(lines):
    return [l for l in (x.strip() for x in lines) if l and not l.startswith("#") and not PIN.fullmatch(l)]


@pytest.mark.parametrize("line", ["flask", "pytest>=8", "requests~=2.31", "anthropic==2.*", "flask==3.1.2 ; python_version>'3'"])
def test_checker_flags_unpinned_lines(line):
    assert unpinned([line]) == [line]


def test_checker_accepts_exact_pins_comments_and_blanks():
    assert unpinned(["flask==3.1.2", "# note", "", "  pytest==8.4.2  "]) == []


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt"])
def test_every_requirement_is_pinned_to_an_exact_version(name):
    with open(os.path.join(os.path.dirname(PATH), name), encoding="utf-8") as f:
        assert unpinned(f.read().splitlines()) == []
