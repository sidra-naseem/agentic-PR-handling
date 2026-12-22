"""Schema versions of a SQLite database: python scripts/migrate.py status|up <db> | down <db> <version> --yes.
`down` deletes data (it drops tables a migration made): back up the database first."""
import os, sqlite3, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import auth

USAGE = "usage: migrate.py status|up <db>  |  migrate.py down <db> <version> --yes"


def main(argv):
    args = [a for a in argv if a != "--yes"]
    yes = len(args) != len(argv)
    cmd = args[0] if args else None
    ok = (cmd in ("status", "up") and len(args) == 2) or (cmd == "down" and len(args) == 3 and args[2].isdigit() and yes)
    if not ok:
        print(USAGE, file=sys.stderr)
        return 2
    con = sqlite3.connect(args[1])
    try:
        if cmd == "up":
            auth.migrate(con)
        elif cmd == "down":
            auth.rollback(con, int(args[2]))
        print(f"{args[1]}: version {auth.schema_version(con)} of {len(auth.MIGRATIONS)}")
    except auth.AuthError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
