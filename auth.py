"""Accounts: password hashing, input rules, auth tables, admin creation. No Flask here."""
import re, sqlite3
from werkzeug.security import check_password_hash, generate_password_hash

MIN_LEN, MAX_LEN = 12, 128
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
SCHEMA = """
CREATE TABLE IF NOT EXISTS Users (UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Email TEXT NOT NULL UNIQUE COLLATE NOCASE, PasswordHash TEXT NOT NULL,
    CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, IsAdmin INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS AuthEvents (EventID INTEGER PRIMARY KEY AUTOINCREMENT,
    At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, Email TEXT, IP TEXT, Event TEXT NOT NULL, Outcome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS UserCustomers (UserID INTEGER NOT NULL, CustomerID INTEGER NOT NULL,
    PRIMARY KEY (UserID, CustomerID));
"""


class AuthError(ValueError):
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


def make_admin(path, email, password):
    """Create an admin user (adds the auth tables to an older database first)."""
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    con = sqlite3.connect(path)
    try:
        con.executescript(SCHEMA)
        con.execute("INSERT INTO Users(Email, PasswordHash, IsAdmin) VALUES (?, ?, 1)", (email, hash_password(password)))
        con.commit()
    except sqlite3.IntegrityError:
        raise AuthError("user already exists") from None
    finally:
        con.close()
