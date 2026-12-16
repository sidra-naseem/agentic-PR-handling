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
