import os, sqlite3, subprocess, sys
import pytest
import seed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import backup_local


def fake_export(tmp_path, bad=False):
    """An export function that writes a made-up dump the way `wrangler d1 export` does (never touches Cloudflare)."""
    db = str(tmp_path / "src.db")
    seed.make_db(db)
    con = sqlite3.connect(db)
    lines = [l for l in con.iterdump() if l not in ("BEGIN TRANSACTION;", "COMMIT;")]
    con.close()
    if bad:
        lines = [l for l in lines if l.startswith("CREATE")]  # schema only: no customers
    def export(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("PRAGMA defer_foreign_keys=TRUE;\n" + "\n".join(lines) + "\n")
    return export


def test_backup_keeps_the_sql_dump_and_a_restored_db(tmp_path):
    dest = tmp_path / "out"
    report = backup_local.run_backup(str(dest), "2027-01-01", fake_export(tmp_path))
    assert sorted(os.listdir(dest)) == ["d1-2027-01-01.db", "d1-2027-01-01.sql"]
    con = sqlite3.connect(str(dest / "d1-2027-01-01.db"))
    assert con.execute("SELECT COUNT(*) FROM Customers").fetchone()[0] == report["counts"]["Customers"] == 2
    con.close()


def test_a_dump_without_customers_is_refused_and_leaves_no_files(tmp_path):
    dest = tmp_path / "out"
    with pytest.raises(backup_local.BackupError, match="Customers"):
        backup_local.run_backup(str(dest), "2027-01-01", fake_export(tmp_path, bad=True))
    assert os.listdir(dest) == []


def test_an_existing_backup_for_the_day_is_never_overwritten(tmp_path):
    dest = tmp_path / "out"
    export = fake_export(tmp_path)
    backup_local.run_backup(str(dest), "2027-01-01", export)
    before = (dest / "d1-2027-01-01.sql").read_bytes()
    with pytest.raises(backup_local.BackupError, match="already exists"):
        backup_local.run_backup(str(dest), "2027-01-01", export)
    assert (dest / "d1-2027-01-01.sql").read_bytes() == before


def test_a_failing_export_leaves_no_partial_files(tmp_path):
    def broken(path):
        open(path, "w").write("half")
        raise backup_local.BackupError("export failed")
    dest = tmp_path / "out"
    with pytest.raises(backup_local.BackupError, match="export failed"):
        backup_local.run_backup(str(dest), "2027-01-01", broken)
    assert os.listdir(dest) == []


def test_wrangler_export_calls_the_remote_export_of_the_named_database(monkeypatch):
    calls = []
    monkeypatch.setattr(backup_local.shutil, "which", lambda n: "/bin/wrangler")
    monkeypatch.setattr(backup_local.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    backup_local.wrangler_export("x.sql")
    cmd, kw = calls[0]
    assert cmd == ["/bin/wrangler", "d1", "export", "cache-mgmt", "--remote", "--output", "x.sql"]
    assert kw["stdout"] is subprocess.DEVNULL  # the printed link would expose the dump
    assert kw["check"] is True and kw["timeout"] > 0 and "shell" not in kw


def test_wrangler_export_reports_a_missing_wrangler(monkeypatch):
    monkeypatch.setattr(backup_local.shutil, "which", lambda n: None)
    with pytest.raises(backup_local.BackupError, match="wrangler"):
        backup_local.wrangler_export("x.sql")


def test_wrangler_export_reports_a_failed_command(monkeypatch):
    import subprocess
    def boom(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)
    monkeypatch.setattr(backup_local.shutil, "which", lambda n: "/bin/wrangler")
    monkeypatch.setattr(backup_local.subprocess, "run", boom)
    with pytest.raises(backup_local.BackupError, match="export failed"):
        backup_local.wrangler_export("x.sql")


def test_main_prints_counts_only_and_returns_zero(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(backup_local, "wrangler_export", fake_export(tmp_path))
    assert backup_local.main(["--dir", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "Customers: 2" in out and "INSERT" not in out


def test_main_returns_one_on_failure(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(backup_local, "wrangler_export", fake_export(tmp_path, bad=True))
    assert backup_local.main(["--dir", str(tmp_path / "out")]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_default_folder_is_git_ignored():
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
        ignored = f.read().split()
    assert backup_local.DEFAULT_DIR.split(os.sep)[0] + "/" in ignored
