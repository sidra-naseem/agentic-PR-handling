"""Accounts: password hashing, input rules, auth tables, admin creation. No Flask here."""
import re, sqlite3
from werkzeug.security import check_password_hash, generate_password_hash

MIN_LEN, MAX_LEN = 12, 128
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
SCHEMA = """
CREATE TABLE IF NOT EXISTS Users (UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Email TEXT NOT NULL UNIQUE COLLATE NOCASE, PasswordHash TEXT NOT NULL,
    CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, IsAdmin INTEGER NOT NULL DEFAULT 0, CustomerID INTEGER);
CREATE TABLE IF NOT EXISTS AuthEvents (EventID INTEGER PRIMARY KEY AUTOINCREMENT,
    At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, Email TEXT, IP TEXT, Event TEXT NOT NULL, Outcome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS Invites (Email TEXT PRIMARY KEY COLLATE NOCASE, CustomerID INTEGER NOT NULL);
"""


class AuthError(ValueError):
    pass


class NotInvited(AuthError):
    pass


class Duplicate(AuthError):
    pass


def hash_password(password):
    return generate_password_hash(password, method="scrypt")


def verify_password(stored, password):
    try:
        return check_password_hash(stored, password)
    except (ValueError, TypeError):
        return False


def password_error(password):
    if not isinstance(password, str) or not MIN_LEN <= len(password) <= MAX_LEN:
        return f"password must be {MIN_LEN} to {MAX_LEN} characters"


def email_error(email):
    if not isinstance(email, str) or len(email) > 254 or not EMAIL.fullmatch(email):
        return "a valid email is required"


def require_secret(env):
    key = (env.get("SECRET_KEY") or "").strip()
    if not key:
        raise RuntimeError("SECRET_KEY must be set in the environment")
    return key


def migrate(con):
    """Create missing auth tables and add columns an older database lacks."""
    con.executescript(SCHEMA)
    if "CustomerID" not in [r[1] for r in con.execute("PRAGMA table_info(Users)")]:
        con.execute("ALTER TABLE Users ADD COLUMN CustomerID INTEGER")
        con.commit()


def insert_user(con, email, password, admin, customer_id=None):
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    try:
        con.execute("INSERT INTO Users(Email, PasswordHash, IsAdmin, CustomerID) VALUES (?, ?, ?, ?)",
                    (email, hash_password(password), admin, customer_id))
    except sqlite3.IntegrityError:
        raise Duplicate("user already exists") from None


def make_admin(path, email, password):
    """Create an admin user (adds the auth tables to an older database first)."""
    con = sqlite3.connect(path)
    try:
        migrate(con)
        insert_user(con, email, password, 1)
        con.commit()
    finally:
        con.close()


def add_invite(path, email, customer_id):
    """Allow one email to sign up as a user of one customer."""
    if email_error(email):
        raise AuthError(email_error(email))
    con = sqlite3.connect(path)
    try:
        migrate(con)
        if not con.execute("SELECT 1 FROM Customers WHERE CustomerID=?", (customer_id,)).fetchone():
            raise AuthError("unknown customer")
        con.execute("INSERT INTO Invites(Email, CustomerID) VALUES (?, ?)", (email, customer_id))
        con.commit()
    except sqlite3.IntegrityError:
        raise AuthError("invite already exists") from None
    finally:
        con.close()


def create_user(con, email, password):
    """Signup: only an invited email, as a non-admin user of the invited customer. The invite is used up."""
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    if con.execute("SELECT 1 FROM Users WHERE Email=?", (email,)).fetchone():
        raise Duplicate("user already exists")
    invite = con.execute("SELECT CustomerID FROM Invites WHERE Email=?", (email,)).fetchone()
    if not invite:
        raise NotInvited("signup is by invitation only")
    insert_user(con, email, password, 0, invite[0])
    con.execute("DELETE FROM Invites WHERE Email=?", (email,))
    con.commit()
