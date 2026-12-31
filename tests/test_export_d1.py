import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import export_d1


def test_export_writes_schema_and_seed(tmp_path):
    export_d1.export(str(tmp_path))
    schema = (tmp_path / "schema.sql").read_text()
    seed = (tmp_path / "seed.sql").read_text()
    assert "CREATE TABLE Customers" in schema
    assert "CREATE TABLE Routes" in schema
    assert "INSERT" not in schema
    assert 'INSERT INTO "Customers"' in seed
    assert "Acme_WH001" in seed and "Beta_WH002" in seed
    assert 'INSERT INTO "Routes"' in seed
    assert "'LON'" in seed and "'MAN'" in seed
    assert "CREATE" not in seed


def test_export_has_no_transaction_or_sequence_lines(tmp_path):
    export_d1.export(str(tmp_path))
    for name in ("schema.sql", "seed.sql"):
        text = (tmp_path / name).read_text()
        assert "BEGIN" not in text and "COMMIT" not in text
        assert "sqlite_sequence" not in text


def test_committed_files_match_export(tmp_path):
    export_d1.export(str(tmp_path))
    for name in ("schema.sql", "seed.sql"):
        with open(os.path.join(ROOT, "worker", name)) as f:
            assert f.read() == (tmp_path / name).read_text()


def test_routes_lookup_has_an_index_and_the_query_uses_it(tmp_path):
    import sqlite3, seed
    path = str(tmp_path / "t.db")
    seed.make_db(path)
    plan = sqlite3.connect(path).execute(
        "EXPLAIN QUERY PLAN SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", (1, "V1")).fetchall()
    assert "ix_routes_cust_set" in plan[0][3]
    export_d1.export(str(tmp_path))
    assert "CREATE INDEX ix_routes_cust_set ON Routes (CustomerID, SourceSet)" in (tmp_path / "schema.sql").read_text()
