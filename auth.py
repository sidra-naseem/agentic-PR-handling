"""Accounts: password hashing, input rules, auth tables, admin creation. No Flask here."""
import base64, datetime, hashlib, logging, math, re, secrets, sqlite3, time, typing
from werkzeug.security import check_password_hash, generate_password_hash
import textsafe

MIN_LEN, MAX_LEN = 12, 128
RESET_HOURS = 1
MAX_FAILS, WINDOW = 5, 15 * 60  # per IP
EMAIL_MAX_FAILS = 50  # per email from any IP: stops spread-out guessing, but 5 bad tries cannot lock a user out
PUBLIC_LIMIT, PUBLIC_WINDOW = 10, 3600  # signup and reset, per IP
WRITE_LIMIT, WRITE_WINDOW = 120, 60  # data changes, per user
MAX_RATE_WINDOW = 3600
PBKDF2_ITERATIONS = 100_000  # the most Cloudflare Workers allow
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
SCHEMA = """
CREATE TABLE IF NOT EXISTS Users (UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Email TEXT NOT NULL UNIQUE COLLATE NOCASE, PasswordHash TEXT NOT NULL,
    CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, IsAdmin INTEGER NOT NULL DEFAULT 0, CustomerID INTEGER);
CREATE TABLE IF NOT EXISTS AuthEvents (EventID INTEGER PRIMARY KEY AUTOINCREMENT,
    At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, Email TEXT, IP TEXT, Event TEXT NOT NULL, Outcome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ResetTokens (TokenHash TEXT PRIMARY KEY, UserID INTEGER NOT NULL, ExpiresAt TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS LoginFailures (Key TEXT NOT NULL, At REAL NOT NULL);
CREATE TABLE IF NOT EXISTS Invites (Email TEXT PRIMARY KEY COLLATE NOCASE, CustomerID INTEGER NOT NULL);
"""
VERSIONS_TABLE = """CREATE TABLE IF NOT EXISTS SchemaMigrations (Version INTEGER PRIMARY KEY, Name TEXT NOT NULL,
    AppliedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"""


class Migration(typing.NamedTuple):
    version: int
    name: str
    up: str
    down: str


# Numbered from 1, never edited once released; a change is a new entry with its own down script.
MIGRATIONS = [
    Migration(1, "auth tables", SCHEMA, "DROP TABLE IF EXISTS Users; DROP TABLE IF EXISTS AuthEvents; "
              "DROP TABLE IF EXISTS ResetTokens; DROP TABLE IF EXISTS LoginFailures; DROP TABLE IF EXISTS Invites;"),
    Migration(2, "session revocation", "ALTER TABLE Users ADD COLUMN SessionsRevokedAt INTEGER NOT NULL DEFAULT 0;",
              "ALTER TABLE Users DROP COLUMN SessionsRevokedAt;"),
    Migration(3, "rate hits", "CREATE TABLE IF NOT EXISTS RateHits (Key TEXT NOT NULL, At REAL NOT NULL);",
              "DROP TABLE IF EXISTS RateHits;"),
    Migration(4, "limiter and audit indexes",
              "CREATE INDEX IF NOT EXISTS ix_ratehits_key_at ON RateHits (Key, At); "
              "CREATE INDEX IF NOT EXISTS ix_loginfailures_key_at ON LoginFailures (Key, At); "
              "CREATE INDEX IF NOT EXISTS ix_authevents_at ON AuthEvents (At);",
              "DROP INDEX IF EXISTS ix_ratehits_key_at; DROP INDEX IF EXISTS ix_loginfailures_key_at; "
              "DROP INDEX IF EXISTS ix_authevents_at;"),
]

log = logging.getLogger("auth")


def audit(con, event, outcome, email=None, ip=None):
    """Record one auth event. Never stores secrets, and a storage failure never breaks the caller."""
    email = email.strip()[:254] if isinstance(email, str) else None
    log.info("auth event=%s outcome=%s ip=%s", event, outcome, ip)
    try:
        con.execute("INSERT INTO AuthEvents(Email, IP, Event, Outcome) VALUES (?, ?, ?, ?)", (email, ip, event, outcome))
        con.commit()
    except sqlite3.Error:
        log.warning("auth audit write failed for event=%s", event)


class AuthError(ValueError):
    pass


class NotInvited(AuthError):
    pass


class Duplicate(AuthError):
    pass


class BadToken(AuthError):
    pass


def hash_password(password):
    return generate_password_hash(password, method="scrypt")


def verify_password(stored, password):
    try:
        return check_password_hash(stored, password)
    except (ValueError, TypeError):
        return False


DUMMY_HASH = hash_password("dummy password for equal timing")


def authenticate(con, email, password):
    """Return the user row for a good email and password, else None. Unknown email costs the same hash check."""
    if not isinstance(email, str) or not isinstance(password, str) or len(password) > MAX_LEN:
        return None
    email = textsafe.clean(email)
    row = con.execute("SELECT UserID, Email, PasswordHash, IsAdmin, CustomerID FROM Users WHERE Email=?", (email,)).fetchone() if email else None
    good = verify_password(row[2] if row else DUMMY_HASH, password)
    return row if row and good else None


def clock():
    return time.time()


def login_keys(email, ip):
    """Counters a login attempt belongs to: its IP, and its email when there is one."""
    if not isinstance(email, str):
        return [f"ip:{ip}"]
    return [f"ip:{ip}", f"email:{(textsafe.clean(email) or email).strip().lower()[:254]}"]


def fail_limit(key):
    return EMAIL_MAX_FAILS if key.startswith("email:") else MAX_FAILS


def blocked_for(con, keys):
    """Seconds until a login attempt is allowed again; 0 means allowed now."""
    now, wait = clock(), 0
    for key in keys:
        times = [r[0] for r in con.execute("SELECT At FROM LoginFailures WHERE Key=? AND At>? ORDER BY At", (key, now - WINDOW))]
        limit = fail_limit(key)
        if len(times) >= limit:
            wait = max(wait, math.ceil(times[-limit] + WINDOW - now))
    return wait


def record_failure(con, keys):
    now = clock()
    con.execute("DELETE FROM LoginFailures WHERE At<=?", (now - WINDOW,))
    con.executemany("INSERT INTO LoginFailures(Key, At) VALUES (?, ?)", [(k, now) for k in keys])
    con.commit()


def rate_wait(con, key, limit, window):
    """Count one hit on key; seconds to wait if it already has `limit` hits in the last `window` seconds, else 0."""
    now = clock()
    con.execute("DELETE FROM RateHits WHERE At<=?", (now - MAX_RATE_WINDOW,))
    times = [r[0] for r in con.execute("SELECT At FROM RateHits WHERE Key=? AND At>? ORDER BY At", (key, now - window))]
    if len(times) >= limit:
        con.commit()
        return math.ceil(times[0] + window - now)
    con.execute("INSERT INTO RateHits(Key, At) VALUES (?, ?)", (key, now))
    con.commit()
    return 0


def now_ms():
    return int(clock() * 1000)


def revoke_sessions(con, user_id):
    """Every session of this user issued up to now stops working (logout, password change). Same rule as the Worker."""
    con.execute("UPDATE Users SET SessionsRevokedAt=? WHERE UserID=?", (now_ms(), user_id))


def session_iat(revoked_at):
    """Issue time for a new session: now, but always after the last revocation (same millisecond included)."""
    return max(now_ms(), (revoked_at or 0) + 1)


def session_valid(iat, revoked_at):
    return not (revoked_at and revoked_at > 0 and (iat or 0) <= revoked_at)


def clear_failures(con, keys):
    con.executemany("DELETE FROM LoginFailures WHERE Key=?", [(k,) for k in keys])
    con.commit()


def unlock(path, email):
    con = sqlite3.connect(path)
    try:
        migrate(con)
        clear_failures(con, login_keys(email, "")[1:])
    finally:
        con.close()


def cookie_secure(env):
    return env.get("COOKIE_SECURE") == "1"


def password_error(password):
    if not isinstance(password, str) or not MIN_LEN <= len(password) <= MAX_LEN:
        return f"password must be {MIN_LEN} to {MAX_LEN} characters"


def email_error(email):
    email = textsafe.clean(email)
    if email is None or len(email) > 254 or not EMAIL.fullmatch(email):
        return "a valid email is required"


def require_secret(env):
    key = (env.get("SECRET_KEY") or "").strip()
    if not key:
        raise RuntimeError("SECRET_KEY must be set in the environment")
    return key


def schema_version(con):
    """Highest applied migration; 0 for a database that has none recorded."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='SchemaMigrations'").fetchone():
        return 0
    return con.execute("SELECT COALESCE(MAX(Version), 0) FROM SchemaMigrations").fetchone()[0]


def _run(con, script, record):
    """Run a script and its bookkeeping row in one transaction: all of it or none of it."""
    try:
        con.executescript(f"BEGIN; {script} {record}; COMMIT;")
    except sqlite3.Error:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise


def _adopt_legacy(con):
    """A database made before versions were recorded may lack Users.CustomerID; add it, keep every row."""
    has_users = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='Users'").fetchone()
    if has_users and "CustomerID" not in [r[1] for r in con.execute("PRAGMA table_info(Users)")]:
        con.execute("ALTER TABLE Users ADD COLUMN CustomerID INTEGER")
        con.commit()


def migrate(con, target=None):
    """Apply pending migrations in order, up to target (default: the latest). Each one is atomic."""
    target = len(MIGRATIONS) if target is None else target
    if not 0 <= target <= len(MIGRATIONS):
        raise AuthError(f"unknown schema version {target}")
    con.executescript(VERSIONS_TABLE)
    current = schema_version(con)
    if current == 0:
        _adopt_legacy(con)
    for m in MIGRATIONS[current:target]:
        _run(con, m.up, f"INSERT INTO SchemaMigrations(Version, Name) VALUES ({m.version}, '{m.name}')")  # noqa: S608 - version and name are code constants


def rollback(con, target):
    """Undo migrations, newest first, until the schema is at target. Destructive: back up first."""
    con.executescript(VERSIONS_TABLE)
    current = schema_version(con)
    if not 0 <= target <= current:
        raise AuthError(f"cannot roll back to {target} from {current}")
    for m in reversed(MIGRATIONS[target:current]):
        _run(con, m.down, f"DELETE FROM SchemaMigrations WHERE Version={m.version}")  # noqa: S608 - version is a code constant


def insert_user(con, email, password, admin, customer_id=None):
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    email = textsafe.clean(email)
    try:
        con.execute("INSERT INTO Users(Email, PasswordHash, IsAdmin, CustomerID) VALUES (?, ?, ?, ?)",
                    (email, hash_password(password), admin, customer_id))
    except sqlite3.IntegrityError:
        raise Duplicate("user already exists") from None


def pbkdf2_hash(password, salt=None):
    """Hash the Cloudflare Worker can verify (Web Crypto has no scrypt): pbkdf2-sha256$iterations$salt$hash."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS, 32)
    return "$".join(["pbkdf2-sha256", str(PBKDF2_ITERATIONS), base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def worker_user_sql(email, password, customer_id):
    """SQL to add one user to the Worker's D1 (customer_id None means admin). Run it with wrangler d1 execute."""
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    quoted = email.replace("'", "''")
    customer = "NULL" if customer_id is None else str(int(customer_id))
    return (f"INSERT INTO Users(Email, PasswordHash, IsAdmin, CustomerID) VALUES "  # noqa: S608 - column names are constants
            f"('{quoted}', '{pbkdf2_hash(password)}', {0 if customer_id is not None else 1}, {customer});\n")


def make_admin(path, email, password):
    """Create an admin user (adds the auth tables to an older database first)."""
    con = sqlite3.connect(path)
    try:
        migrate(con)
        insert_user(con, email, password, 1)
        con.commit()
    finally:
        con.close()


def add_user(path, email, password, customer_id):
    """Create a non-admin user of one customer, with a password set by the admin."""
    con = sqlite3.connect(path)
    try:
        migrate(con)
        if not con.execute("SELECT 1 FROM Customers WHERE CustomerID=?", (customer_id,)).fetchone():
            raise AuthError("unknown customer")
        insert_user(con, email, password, 0, customer_id)
        con.commit()
    finally:
        con.close()


def set_password(path, email, password):
    """Set a user's password directly (admin, local) and drop any pending reset tokens."""
    problem = password_error(password)
    if problem:
        raise AuthError(problem)
    con = sqlite3.connect(path)
    try:
        migrate(con)
        user = con.execute("SELECT UserID FROM Users WHERE Email=?", (email,)).fetchone()
        if not user:
            raise AuthError("no such user")
        con.execute("UPDATE Users SET PasswordHash=? WHERE UserID=?", (hash_password(password), user[0]))
        con.execute("DELETE FROM ResetTokens WHERE UserID=?", user)
        revoke_sessions(con, user[0])
        con.commit()
    finally:
        con.close()


def add_invite(path, email, customer_id):
    """Allow one email to sign up as a user of one customer."""
    if email_error(email):
        raise AuthError(email_error(email))
    email = textsafe.clean(email)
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


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_reset(path, email):
    """One-time token (valid 1 hour) for the admin to hand to a user. Only its hash is stored."""
    token = secrets.token_urlsafe(32)
    con = sqlite3.connect(path)
    try:
        migrate(con)
        user = con.execute("SELECT UserID FROM Users WHERE Email=?", (email,)).fetchone()
        if not user:
            raise AuthError("no such user")
        con.execute("DELETE FROM ResetTokens WHERE UserID=?", user)
        expires = (_now() + datetime.timedelta(hours=RESET_HOURS)).isoformat()
        con.execute("INSERT INTO ResetTokens(TokenHash, UserID, ExpiresAt) VALUES (?, ?, ?)", (_digest(token), user[0], expires))
        con.commit()
    finally:
        con.close()
    return token


def reset_password(con, email, token, password):
    """Set a new password with a valid token. Every token failure gives the same BadToken."""
    problem = password_error(password)
    if problem:
        raise AuthError(problem)
    email = textsafe.clean(email)
    if email is None or not isinstance(token, str):
        raise BadToken("invalid or expired token")
    row = con.execute("SELECT u.UserID FROM ResetTokens t JOIN Users u ON u.UserID = t.UserID"
                      " WHERE t.TokenHash=? AND u.Email=? AND t.ExpiresAt>?",
                      (_digest(token), email, _now().isoformat())).fetchone()
    if not row:
        raise BadToken("invalid or expired token")
    con.execute("UPDATE Users SET PasswordHash=? WHERE UserID=?", (hash_password(password), row[0]))
    con.execute("DELETE FROM ResetTokens WHERE UserID=?", row)
    revoke_sessions(con, row[0])
    con.commit()


def create_user(con, email, password):
    """Signup: only an invited email, as a non-admin user of the invited customer. The invite is used up."""
    problem = email_error(email) or password_error(password)
    if problem:
        raise AuthError(problem)
    email = textsafe.clean(email)
    if con.execute("SELECT 1 FROM Users WHERE Email=?", (email,)).fetchone():
        raise Duplicate("user already exists")
    invite = con.execute("SELECT CustomerID FROM Invites WHERE Email=?", (email,)).fetchone()
    if not invite:
        raise NotInvited("signup is by invitation only")
    insert_user(con, email, password, 0, invite[0])
    con.execute("DELETE FROM Invites WHERE Email=?", (email,))
    con.commit()
