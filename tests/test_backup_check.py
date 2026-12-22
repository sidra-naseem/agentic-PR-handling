import os, sqlite3, subprocess, sys
import pytest
import seed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import backup_check


@pytest.fixture
def dump(tmp_path):
    """A made-up dump in the shape of `wrangler d1 export`: schema plus INSERTs, no transaction lines."""
    db = str(tmp_path / "src.db")
    seed.make_db(db)
    con = sqlite3.connect(db)
    path = tmp_path / "dump.sql"
    path.write_text("PRAGMA defer_foreign_keys=TRUE;\n" + "\n".join(
        l for l in con.iterdump() if l not in ("BEGIN TRANSACTION;", "COMMIT;")) + "\n", encoding="utf-8")
    con.close()
    return str(path)


def test_restore_counts_every_table(dump, tmp_path):
    report = backup_check.restore(dump, str(tmp_path / "scratch.db"))
    assert report["counts"]["Customers"] == 2 and report["counts"]["Routes"] == 2
    assert report["integrity"] == "ok" and report["orphans"] == 0
    assert report["per_customer"] == {1: 2}


def test_restore_builds_a_scratch_db_not_the_real_one(dump, tmp_path):
    target = str(tmp_path / "scratch.db")
    backup_check.restore(dump, target)
    assert os.path.exists(target)
    with pytest.raises(ValueError, match="cache_data.db"):
        backup_check.restore(dump, os.path.join(ROOT, "cache_data.db"))


def test_compare_flags_wrong_counts_and_missing_tables():
    counts = {"Customers": 2, "Routes": 2}
    assert backup_check.compare(counts, {"Customers": 2, "Routes": 2}) == []
    msgs = backup_check.compare(counts, {"Routes": 3, "Users": 1})
    assert any("Routes" in m and "3" in m and "2" in m for m in msgs) and any("Users" in m for m in msgs)


def test_orphan_routes_are_reported(dump, tmp_path):
    with open(dump, "a", encoding="utf-8") as f:
        f.write("DELETE FROM Customers WHERE CustomerID=2;\nDELETE FROM Customers WHERE CustomerID=1;\n")
    report = backup_check.restore(dump, str(tmp_path / "scratch.db"))
    assert report["orphans"] == 2


def test_parse_expect():
    assert backup_check.parse_expect("Customers=6,Routes=7751") == {"Customers": 6, "Routes": 7751}
    with pytest.raises(ValueError):
        backup_check.parse_expect("Customers")


def run_cli(*args):
    return subprocess.run([sys.executable, "scripts/backup_check.py", *args], cwd=ROOT, capture_output=True, text=True)


def test_cli_exit_codes(dump, tmp_path):
    ok = run_cli(dump, "--expect", "Customers=2,Routes=2")
    assert ok.returncode == 0 and "Routes: 2" in ok.stdout
    assert run_cli(dump, "--expect", "Routes=99").returncode == 1


def test_cli_reports_a_broken_dump_without_a_traceback(tmp_path):
    bad = tmp_path / "bad.sql"
    bad.write_text("THIS IS NOT SQL;", encoding="utf-8")
    res = run_cli(str(bad))
    assert res.returncode == 1 and "Traceback" not in res.stderr and "restore failed" in res.stdout


@pytest.mark.parametrize("args", [["--expect"], ["--expect", "Customers"], ["--expect", "Routes=x"]])
def test_cli_bad_expect_is_a_message_not_a_traceback(dump, args):
    res = run_cli(dump, *args)
    assert res.returncode == 2 and "Traceback" not in res.stderr and "--expect" in res.stdout


def test_main_passes_a_good_dump_and_prints_counts_only(dump, capsys):
    assert backup_check.main([dump, "--expect", "Customers=2,Routes=2"]) == 0
    out = capsys.readouterr().out
    assert "Customers: 2" in out and "integrity: ok" in out and "FAIL" not in out


def test_main_fails_on_a_count_mismatch(dump, capsys):
    assert backup_check.main([dump, "--expect", "Routes=99"]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_main_fails_on_an_unreadable_dump(tmp_path, capsys):
    assert backup_check.main([str(tmp_path / "missing.sql")]) == 1
    assert "restore failed" in capsys.readouterr().out


def test_main_without_arguments_prints_usage_and_exits_2(capsys):
    assert backup_check.main([]) == 2
