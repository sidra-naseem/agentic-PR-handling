"""Build SourceSet 'V2' = one copy of each distinct route in 'V1': python scripts/dedupe_v2.py [--db PATH] [--apply] [--sql]
Duplicate = same CustomerID and same 26 route columns. V1 is never changed or deleted (it stays the record); the
lowest RouteID of each group is copied into V2. Dry run by default; prints counts only, never row content.
--sql prints the same statement for D1 (wrangler d1 execute); it does nothing when V2 already has rows."""
import argparse, os, sqlite3, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import COLS, DB_PATH

LIST = ",".join(COLS)
SQL = (f"INSERT INTO Routes ({LIST},CustomerID,SourceSet,SourceFile,SourceRow)\n"  # noqa: S608 - COLS are constants
       f"SELECT {LIST},CustomerID,'V2',SourceFile,SourceRow FROM Routes\n"
       f"WHERE RouteID IN (SELECT MIN(RouteID) FROM Routes WHERE SourceSet='V1' GROUP BY CustomerID,{LIST})\n"
       "AND NOT EXISTS (SELECT 1 FROM Routes WHERE SourceSet='V2') ORDER BY RouteID;")


class DedupeError(Exception):
    pass


def counts(con):
    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    return {"v1": one("SELECT COUNT(*) FROM Routes WHERE SourceSet='V1'"),
            "unique": one(f"SELECT COUNT(*) FROM (SELECT 1 FROM Routes WHERE SourceSet='V1' GROUP BY CustomerID,{LIST})"),  # noqa: S608
            "v2": one("SELECT COUNT(*) FROM Routes WHERE SourceSet='V2'")}


def apply(con):
    before = counts(con)
    if before["v1"] == 0:
        raise DedupeError("no V1 routes to copy")
    if before["v2"]:
        raise DedupeError("V2 already has rows; refusing to add more")
    try:
        con.execute(SQL)
        after = counts(con)
        if after["v2"] != before["unique"] or after["v1"] != before["v1"]:
            raise DedupeError(f"count check failed: {after}")
    except Exception:
        con.rollback()
        raise
    con.commit()
    return after


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--db", default=DB_PATH)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--sql", action="store_true")
    a = p.parse_args(argv)
    if a.sql:
        print(SQL)
        return 0
    con = sqlite3.connect(a.db)
    try:
        c = apply(con) if a.apply else counts(con)
    except DedupeError as e:
        print(f"refused: {e}")
        return 1
    print(f"{'applied' if a.apply else 'dry run'}: v1={c['v1']} unique={c['unique']} v2={c['v2']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
