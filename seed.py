"""Create a database with the app schema and a few made-up rows: python seed.py [path]."""
import sqlite3, sys
from app import COLS, DB_PATH, STR_COLS
from auth import SCHEMA

ROUTE = dict.fromkeys(COLS, 1) | {c: "x" for c in STR_COLS}


def make_db(path):
    cols = ",".join(f"{c} {'TEXT' if c in STR_COLS else 'INTEGER'} NOT NULL" for c in COLS)
    con = sqlite3.connect(path)
    con.executescript(f"""
        CREATE TABLE Customers (CustomerID INTEGER PRIMARY KEY AUTOINCREMENT,
                                CustomerCache TEXT NOT NULL UNIQUE);
        CREATE TABLE Routes (RouteID INTEGER PRIMARY KEY AUTOINCREMENT, {cols},
                             CustomerID INTEGER NOT NULL, SourceSet TEXT NOT NULL,
                             SourceFile TEXT NOT NULL, SourceRow INTEGER NOT NULL);
        CREATE INDEX ix_routes_cust_set ON Routes (CustomerID, SourceSet);
    """ + SCHEMA)
    con.executemany("INSERT INTO Customers(CustomerCache) VALUES (?)", [("Acme_WH001",), ("Beta_WH002",)])
    rows = [("LON", "ABC", "BA", "ECO", "ITR,PBL", "1,2,3"), ("MAN", "DEF", "AllAirlines", "BUS", "ITR", "")]
    for o, d, a, c, f, r in rows:
        v = ROUTE | dict(Origin=o, Destination=d, Airlines=a, Cabins=c, FareTypes=f, ReturnDays=r)
        v |= dict(MinAdvanceDays=0, MaxAdvanceDays=10)
        con.execute(f"INSERT INTO Routes ({','.join(COLS)},CustomerID,SourceSet,SourceFile,SourceRow)"
                    f" VALUES ({','.join('?' * (len(COLS) + 4))})",
                    [v[k] for k in COLS] + [1, "updated", "seed", 0])
    con.commit()
    con.close()


if __name__ == "__main__":
    make_db(sys.argv[1] if len(sys.argv) > 1 else DB_PATH)
