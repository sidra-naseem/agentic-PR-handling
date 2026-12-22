import os, sqlite3, subprocess, sys
import pytest
import auth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "migrate.py")


def run(*args):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, cwd=ROOT)


def version(path):
    con = sqlite3.connect(path)
    try:
        return auth.schema_version(con)
    finally:
        con.close()


def test_up_then_status_reports_the_latest_version(tmp_path):
    db = str(tmp_path / "t.db")
    assert run("up", db).returncode == 0
    out = run("status", db)
    assert out.returncode == 0 and f"version {len(auth.MIGRATIONS)}" in out.stdout


def test_down_needs_a_version_and_yes_and_changes_nothing_without_them(tmp_path):
    db = str(tmp_path / "t.db")
    run("up", db)
    assert run("down", db, "0").returncode == 2
    assert run("down", db, "--yes").returncode == 2
    assert version(db) == len(auth.MIGRATIONS)


def test_down_with_yes_rolls_back(tmp_path):
    db = str(tmp_path / "t.db")
    run("up", db)
    assert run("down", db, "0", "--yes").returncode == 0
    assert version(db) == 0


@pytest.mark.parametrize("args", [[], ["sideways", "x.db"], ["up"], ["down", "x.db", "abc", "--yes"], ["up", "x.db", "extra"]])
def test_bad_arguments_exit_2_with_usage(args):
    out = run(*args)
    assert out.returncode == 2 and "usage" in out.stderr.lower()

