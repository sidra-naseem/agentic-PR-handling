"""Restore test for a D1/SQLite SQL dump: python scripts/backup_check.py dump.sql [--expect Customers=6,Routes=7751].
Loads the dump into a scratch database in a temp folder (never cache_data.db), then checks integrity, row counts,
orphan routes and routes per customer. Prints counts only, never row content. Exit 1 on any mismatch or failure."""
import os, sqlite3, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(ROOT, "cache_data.db")


def restore(dump_path, scratch_path):
    """Load the dump into a new scratch DB and return {counts, integrity, orphans, per_customer}."""
    if os.path.abspath(scratch_path) == REAL_DB:
        raise ValueError("refusing to restore over cache_data.db")
    if os.path.exists(scratch_path):
        os.remove(scratch_path)
    con = sqlite3.connect(scratch_path)
    try:
        with open(dump_path, encoding="utf-8") as f:
            con.executescript(f.read())
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        report = {"counts": counts, "integrity": con.execute("PRAGMA integrity_check").fetchone()[0],
                  "orphans": 0, "per_customer": {}}
        if {"Routes", "Customers"} <= set(tables):
            report["orphans"] = con.execute(
                "SELECT COUNT(*) FROM Routes WHERE CustomerID NOT IN (SELECT CustomerID FROM Customers)").fetchone()[0]
            report["per_customer"] = dict(con.execute(
                "SELECT CustomerID, COUNT(*) FROM Routes GROUP BY CustomerID ORDER BY CustomerID"))
        return report
    finally:
        con.close()


def parse_expect(text):
    out = {}
    for part in text.split(","):
        name, sep, n = part.partition("=")
        if not sep or not n.strip().isdigit():
            raise ValueError(f"bad --expect entry {part!r}; use Table=count,Table=count")
        out[name.strip()] = int(n)
    return out


def compare(counts, expected):
    msgs = []
    for table, want in expected.items():
        if table not in counts:
            msgs.append(f"{table}: table missing from the restored dump (expected {want} rows)")
        elif counts[table] != want:
            msgs.append(f"{table}: expected {want} rows, restored {counts[table]}")
    return msgs


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    dump, expect = argv[0], {}
    if "--expect" in argv:
        try:
            expect = parse_expect(argv[argv.index("--expect") + 1])
        except (IndexError, ValueError) as e:
            print(f"bad --expect: {e}")
            return 2
    scratch = os.path.join(tempfile.mkdtemp(), "restore_check.db")
    try:
        report = restore(dump, scratch)
    except (sqlite3.Error, OSError, ValueError) as e:
        print(f"restore failed: {e}")
        return 1
    finally:
        if os.path.exists(scratch):
            os.remove(scratch)
    for table, n in report["counts"].items():
        print(f"{table}: {n}")
    print(f"integrity: {report['integrity']}  orphan routes: {report['orphans']}")
    print("routes per customer:", report["per_customer"])
    problems = compare(report["counts"], expect)
    problems += [] if report["integrity"] == "ok" else ["integrity check failed"]
    problems += [] if report["orphans"] == 0 else [f"{report['orphans']} routes point at a missing customer"]
    for p in problems:
        print("FAIL", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
