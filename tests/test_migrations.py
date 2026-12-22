import pathlib
import sqlite3
import pytest
import auth

WORKER = pathlib.Path(__file__).resolve().parent.parent / "worker"
OLD_USERS = "CREATE TABLE Users (UserID INTEGER PRIMARY KEY AUTOINCREMENT, Email TEXT NOT NULL UNIQUE COLLATE NOCASE, " \
            "PasswordHash TEXT NOT NULL, CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, IsAdmin INTEGER NOT NULL DEFAULT 0)"


def tables(con):
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {n: [(r[1], r[2], r[3], r[4]) for r in con.execute(f"PRAGMA table_info({n})")] for n in names}


def test_migrations_are_numbered_from_one_without_gaps_and_all_reversible():
    assert [m.version for m in auth.MIGRATIONS] == list(range(1, len(auth.MIGRATIONS) + 1))
    assert all(m.up.strip() and m.down.strip() and m.name for m in auth.MIGRATIONS)


def test_migrate_on_an_empty_database_applies_everything_and_records_it():
    con = sqlite3.connect(":memory:")
    auth.migrate(con)
    assert auth.schema_version(con) == len(auth.MIGRATIONS)
    assert {"Users", "AuthEvents", "ResetTokens", "LoginFailures", "Invites", "SchemaMigrations"} <= set(tables(con))


def test_migrate_twice_changes_nothing():
    con = sqlite3.connect(":memory:")
    auth.migrate(con)
    before = (tables(con), con.execute("SELECT * FROM SchemaMigrations").fetchall())
    auth.migrate(con)
    assert (tables(con), con.execute("SELECT * FROM SchemaMigrations").fetchall()) == before


def test_an_unversioned_database_keeps_its_rows_and_gains_what_it_lacks():
    con = sqlite3.connect(":memory:")
    con.execute(OLD_USERS)
    con.execute("INSERT INTO Users(Email, PasswordHash) VALUES ('old@example.com', 'x')")
    con.commit()
    assert "SchemaMigrations" not in tables(con)
    auth.migrate(con)
    assert con.execute("SELECT Email FROM Users").fetchall() == [("old@example.com",)]
    assert "CustomerID" in [c[0] for c in tables(con)["Users"]]
    assert auth.schema_version(con) == len(auth.MIGRATIONS)


def test_rollback_to_zero_removes_the_auth_tables_and_up_again_restores_them():
    con = sqlite3.connect(":memory:")
    auth.migrate(con)
    full = tables(con)
    auth.rollback(con, 0)
    assert auth.schema_version(con) == 0
    assert set(tables(con)) == {"SchemaMigrations"}
    auth.migrate(con)
    assert tables(con) == full


@pytest.mark.parametrize("target", range(0, len(auth.MIGRATIONS)))
def test_rolling_back_one_step_at_a_time_matches_a_database_migrated_only_that_far(target):
    full, partial = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    auth.migrate(full)
    auth.rollback(full, target)
    auth.migrate(partial, target)
    assert auth.schema_version(full) == auth.schema_version(partial) == target
    assert tables(full) == tables(partial)


def test_a_failing_migration_changes_nothing_and_is_not_recorded(monkeypatch):
    bad = auth.Migration(len(auth.MIGRATIONS) + 1, "broken", "CREATE TABLE Half (A INTEGER); SELECT * FROM Missing;", "DROP TABLE Half")
    monkeypatch.setattr(auth, "MIGRATIONS", [*auth.MIGRATIONS, bad])
    con = sqlite3.connect(":memory:")
    with pytest.raises(sqlite3.Error):
        auth.migrate(con)
    assert "Half" not in tables(con)
    assert auth.schema_version(con) == len(auth.MIGRATIONS) - 1


def test_rollback_refuses_a_version_that_is_not_applied():
    con = sqlite3.connect(":memory:")
    auth.migrate(con, 1)
    with pytest.raises(auth.AuthError):
        auth.rollback(con, 5)
    with pytest.raises(auth.AuthError):
        auth.migrate(con, 99)


def test_worker_migrations_match_the_flask_schema_and_every_one_has_a_rollback():
    ups = sorted((WORKER / "migrations").glob("*.sql"))
    downs = sorted((WORKER / "rollback").glob("*.sql"))
    assert [p.name for p in ups] == [p.name for p in downs] and ups
    assert [int(p.name[:4]) for p in ups] == list(range(1, len(ups) + 1))
    flask, worker = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    auth.migrate(flask)
    for p in ups:
        worker.executescript(p.read_text(encoding="utf-8"))
    flask_tables = {k: v for k, v in tables(flask).items() if k != "SchemaMigrations"}
    assert tables(worker) == flask_tables
    for p in reversed(downs):
        worker.executescript(p.read_text(encoding="utf-8"))
    assert tables(worker) == {}


def test_the_worker_session_check_runs_against_the_migrated_schema():
    import re
    sql = re.search(r'"(SELECT Email, IsAdmin, CustomerID, SessionsRevokedAt FROM Users WHERE UserID=\?)"',
                    (WORKER / "login.js").read_text(encoding="utf-8")).group(1)
    worker = sqlite3.connect(":memory:")
    for p in sorted((WORKER / "migrations").glob("*.sql")):
        worker.executescript(p.read_text(encoding="utf-8"))
    worker.execute("INSERT INTO Users(Email, PasswordHash, IsAdmin) VALUES ('a@example.com', 'x', 0)")
    assert worker.execute(sql, (1,)).fetchall() == [("a@example.com", 0, None, 0)]
    assert worker.execute(sql, (99,)).fetchall() == []
