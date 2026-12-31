import os, sqlite3, subprocess, sys
import pytest
import seed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import dedupe_v2


def make(tmp_path, copies=(("V1", 1, 0), ("V1", 1, 1), ("V1", 2, 0))):
    """Seed DB (2 made-up routes in set 'updated'), cleared, then one identical route per (set, customer, row) given."""
    path = str(tmp_path / "t.db")
    seed.make_db(path)
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(Routes)")]
    first = con.execute("SELECT * FROM Routes ORDER BY RouteID").fetchone()
    con.execute("DELETE FROM Routes")
    for sset, cid, row in copies:
        v = dict(zip(cols, first, strict=True)) | dict(RouteID=None, SourceSet=sset, CustomerID=cid, SourceRow=row)
        con.execute(f"INSERT INTO Routes VALUES ({','.join('?' * len(cols))})", [v[c] for c in cols])
    con.commit()
    return con


def test_counts_report_total_unique_and_existing_v2(tmp_path):
    assert dedupe_v2.counts(make(tmp_path)) == {"v1": 3, "unique": 2, "v2": 0}


def test_duplicates_are_per_customer_not_global(tmp_path):
    con = make(tmp_path, (("V1", 1, 0), ("V1", 2, 0)))
    assert dedupe_v2.counts(con)["unique"] == 2


def test_apply_copies_one_row_per_group_and_leaves_v1_untouched(tmp_path):
    con = make(tmp_path)
    before = con.execute("SELECT * FROM Routes WHERE SourceSet='V1' ORDER BY RouteID").fetchall()
    dedupe_v2.apply(con)
    assert dedupe_v2.counts(con) == {"v1": 3, "unique": 2, "v2": 2}
    assert con.execute("SELECT * FROM Routes WHERE SourceSet='V1' ORDER BY RouteID").fetchall() == before
    assert con.execute("SELECT MIN(SourceRow) FROM Routes WHERE SourceSet='V2' AND CustomerID=1").fetchone()[0] == 0


def test_apply_refuses_when_v2_exists_and_changes_nothing(tmp_path):
    con = make(tmp_path, (("V1", 1, 0), ("V2", 1, 0)))
    with pytest.raises(dedupe_v2.DedupeError):
        dedupe_v2.apply(con)
    assert con.execute("SELECT COUNT(*) FROM Routes").fetchone()[0] == 2


def test_apply_with_no_v1_rows_refuses(tmp_path):
    with pytest.raises(dedupe_v2.DedupeError):
        dedupe_v2.apply(make(tmp_path, ()))


def test_cli_is_a_dry_run_unless_apply_is_given(tmp_path):
    con = make(tmp_path)
    path = con.execute("PRAGMA database_list").fetchone()[2]
    con.close()
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dedupe_v2.py"), "--db", path],
                         capture_output=True, text=True, check=True).stdout
    assert "dry run" in out and "v1=3" in out and "unique=2" in out
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM Routes").fetchone()[0] == 3


def test_cli_apply_writes_v2_and_prints_counts_only(tmp_path):
    con = make(tmp_path)
    path = con.execute("PRAGMA database_list").fetchone()[2]
    con.close()
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dedupe_v2.py"), "--db", path, "--apply"],
                         capture_output=True, text=True, check=True).stdout
    assert "applied" in out and "v2=2" in out and "LON" not in out
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM Routes WHERE SourceSet='V2'").fetchone()[0] == 2


def test_cli_sql_prints_the_statement_for_d1(tmp_path):
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dedupe_v2.py"), "--sql"],
                         capture_output=True, text=True, check=True).stdout
    assert out.lstrip().startswith("INSERT INTO Routes") and "NOT EXISTS" in out
