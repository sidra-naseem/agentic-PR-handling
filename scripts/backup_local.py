"""Local backup of the live D1 database: python scripts/backup_local.py [--dir DIR]
Exports `cache-mgmt` read-only with wrangler, restores the dump into a scratch SQLite file (same checks as
backup_check.py) and keeps d1-<date>.sql (the recovery file) and d1-<date>.db (open it with any SQLite tool).
Default folder .agent/backups is git-ignored: the files hold real data and password hashes. Prints counts only."""
import os, shutil, sqlite3, subprocess, sys, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup_check

DB_NAME = "cache-mgmt"
DEFAULT_DIR = os.path.join(".agent", "backups")
EXPORT_TIMEOUT = 300


class BackupError(Exception):
    pass


def wrangler_export(path):
    exe = shutil.which("wrangler")
    if exe is None:
        raise BackupError("wrangler not found on PATH (install it and run `wrangler login`)")
    try:
        subprocess.run([exe, "d1", "export", DB_NAME, "--remote", "--output", path], check=True, timeout=EXPORT_TIMEOUT,
                       stdout=subprocess.DEVNULL)  # wrangler prints a one-hour download link for the dump
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        raise BackupError(f"export failed: {type(e).__name__}") from e


def run_backup(dest, today, export=wrangler_export):
    """Export, check and keep the files. Returns the restore report. Raises BackupError and leaves no partial files."""
    os.makedirs(dest, exist_ok=True)
    sql, db = (os.path.join(dest, f"d1-{today}{ext}") for ext in (".sql", ".db"))
    if os.path.exists(sql) or os.path.exists(db):
        raise BackupError(f"d1-{today} already exists in {dest}; not overwriting")
    part_sql, part_db = sql + ".part", db + ".part"
    try:
        export(part_sql)
        report = backup_check.restore(part_sql, part_db)
        problems = []
        if report["integrity"] != "ok":
            problems.append("integrity check failed")
        if report["orphans"]:
            problems.append(f"{report['orphans']} routes point at a missing customer")
        if not report["counts"].get("Customers"):
            problems.append("Customers is empty or missing")
        if problems:
            raise BackupError("; ".join(problems))
        os.replace(part_sql, sql)
        os.replace(part_db, db)
        return report
    except (sqlite3.Error, OSError) as e:
        raise BackupError(f"restore check failed: {type(e).__name__}") from e
    finally:
        for p in (part_sql, part_db):
            if os.path.exists(p):
                os.remove(p)


def main(argv):
    dest = os.path.join(ROOT, DEFAULT_DIR)
    if "--dir" in argv:
        try:
            dest = argv[argv.index("--dir") + 1]
        except IndexError:
            print(__doc__)
            return 2
    try:
        report = run_backup(dest, datetime.date.today().isoformat(), wrangler_export)
    except BackupError as e:
        print("FAIL", e)
        return 1
    for table, n in report["counts"].items():
        print(f"{table}: {n}")
    print(f"integrity: {report['integrity']}  orphan routes: {report['orphans']}  saved in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
