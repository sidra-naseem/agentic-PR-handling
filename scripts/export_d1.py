"""Write worker/schema.sql, seed.sql and auth_schema.sql (auth tables only, IF NOT EXISTS): python scripts/export_d1.py."""
import os, sqlite3, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import seed


def export(outdir):
    path = os.path.join(tempfile.mkdtemp(), "export.db")
    seed.make_db(path)
    con = sqlite3.connect(path)
    lines = [l for l in con.iterdump() if "sqlite_sequence" not in l]
    con.close()
    os.makedirs(outdir, exist_ok=True)
    for name, kind in (("schema.sql", "CREATE"), ("seed.sql", "INSERT")):
        with open(os.path.join(outdir, name), "w", newline="\n") as f:
            f.write("\n".join(l for l in lines if l.startswith(kind)) + "\n")
    with open(os.path.join(outdir, "auth_schema.sql"), "w", newline="\n") as f:  # safe to run on an existing D1
        f.write(seed.SCHEMA.strip() + "\n")


if __name__ == "__main__":
    export(os.path.join(ROOT, "worker"))
