"""Minimal cache-management API + static UI, backed by cache_data.db."""
import csv, datetime, functools, io, logging, os, re, sqlite3, uuid
import auth
import textsafe
from flask import Flask, Response, g, jsonify, request, session
from werkzeug.exceptions import HTTPException

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_data.db")
COLS = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "FlightType", "RequestedFlightType",
        "DayOfWeek", "ReturnDays", "MinAdvanceDays", "MaxAdvanceDays", "IncludeSemiDeferredFares",
        "IncludeAlternateRoutes", "IncludeCorporateFares", "IncludeBaggageOnlyFares",
        "IncludeInstantTicketingFares", "PassengerCountAdult", "PassengerCountYouth", "PassengerCountChild",
        "PassengerCountInfant", "IncludeAdditionalFareTypesNDCAPBL", "IncludeRestrictiveFareTypesNDCAPBL",
        "IncludeFlexibleFareTypesNDCAPBL", "IncludeDeferredFares", "GdsIds", "InstantSearchEnabled"]
SET_NAME = re.compile(r"[A-Za-z0-9_.-]{1,32}")  # same rule as the Worker
STR_COLS = {"Origin", "Destination", "Airlines", "Cabins", "FareTypes", "DayOfWeek", "ReturnDays", "GdsIds"}

app = Flask(__name__, static_folder="static", static_url_path="")
log = logging.getLogger("cache.app")
app.config.update(MAX_CONTENT_LENGTH=1_000_000, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=auth.cookie_secure(os.environ),
                  PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=8))
INSERT = f"INSERT INTO Routes ({','.join(COLS)},CustomerID,SourceSet,SourceFile,SourceRow) VALUES ({','.join('?' * (len(COLS) + 4))})"  # noqa: S608 - column names are constants
UPDATE = f"UPDATE Routes SET {','.join(c + '=?' for c in COLS)} WHERE RouteID=?"  # noqa: S608 - column names are constants


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    if "db" in g:
        g.db.close()


def query(sql, args=()):
    return [dict(r) for r in db().execute(sql, args)]


def run(sql, args=()):
    cur = db().execute(sql, args)
    db().commit()
    return cur


MAX_BULK = 1000
MAX_TEXT = 200  # longest real value is 44 characters; caps what one account can store per row
MAX_ROUTES_PER_CUSTOMER = 50_000  # largest real customer has about 8,000
INT_TEXT = re.compile(r"\s*[+-]?[0-9]+\s*")


def to_int(v):
    """Integers, whole floats and integer strings pass (same rule as the Worker); anything else is None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, str) and INT_TEXT.fullmatch(v):
        v = int(v)
    elif isinstance(v, float) and v.is_integer():
        v = int(v)
    return v if isinstance(v, int) and abs(v) < 2**53 else None


def values(d):
    """Route column values in COLS order; ValueError names the first invalid column."""
    out = []
    for c in COLS:
        v = d.get(c)
        v = textsafe.clean(v) if c in STR_COLS else to_int(v)
        if v is None or (c in STR_COLS and len(v) > MAX_TEXT):
            raise ValueError(f"{c} is invalid")
        out.append(v)
    return out


def bad(msg):
    return jsonify(error=msg), 400


def json_object():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else None


def customer_name():
    """Trimmed name of 1-100 characters from the body, or None."""
    d = json_object()
    name = d.get("name") if d else None
    name = (textsafe.clean(name) or "").strip()
    return name if 0 < len(name) <= 100 else None


def route_rows(cid, version):
    return query("SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", (cid, version))


@app.get("/")
def index():
    return app.send_static_file("index.html")


def audit(event, outcome, email):
    auth.audit(db(), event, outcome, email, request.remote_addr)


def audit_change(event, detail):
    """One AuthEvents row for a successful data change: the actor's email and what was touched (ids and counts only)."""
    audit(event, f"ok {detail}", g.user[1])


def who(row):
    return {"email": row[1], "isAdmin": bool(row[3]), "customerId": row[4]}


def current_user():
    """The session's user as the database sees it now; None if unknown or the session was revoked (logout, reset)."""
    if "uid" not in session:
        return None
    row = db().execute("SELECT UserID, Email, PasswordHash, IsAdmin, CustomerID, SessionsRevokedAt FROM Users WHERE UserID=?",
                       (session.get("uid"),)).fetchone()
    return row[:5] if row and auth.session_valid(session.get("iat"), row[5]) else None


SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; "
                               "style-src 'self'; base-uri 'self'; form-action 'self'; object-src 'none'; frame-ancestors 'none'",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
}


@app.before_request
def assign_request_id():
    """Always generated here: a client-supplied id would be untrusted input in the logs."""
    g.request_id = uuid.uuid4().hex


@app.after_request
def add_security_headers(resp):
    resp.headers.update(SECURITY_HEADERS)
    resp.headers["X-Request-ID"] = g.get("request_id", "-")
    log.info("%s %s %s %s", request.method, request.path, resp.status_code, resp.headers["X-Request-ID"])
    return resp


HTTP_ERRORS = {400: "bad request", 413: "request too large"}


@app.errorhandler(HTTPException)
def http_error(e):
    resp = jsonify(error=HTTP_ERRORS.get(e.code, e.name.lower()))
    resp.status_code = e.code
    if e.code == 405 and e.valid_methods:
        resp.headers["Allow"] = ", ".join(e.valid_methods)
    return resp


@app.errorhandler(Exception)
def unexpected_error(e):
    log.error("unhandled error on %s %s (request %s)", request.method, request.path,
              g.get("request_id", "-"), exc_info=e)
    return jsonify(error="internal error"), 500


PUBLIC = {"/api/login", "/api/logout", "/api/signup", "/api/reset", "/api/me"}
THROTTLED_PUBLIC = {"/api/signup", "/api/reset"}


def throttle(key, limit, window, event):
    """A 429 response if key is over its limit, else None. A limiter storage failure never blocks the request."""
    try:
        wait = auth.rate_wait(db(), key, limit, window)
    except sqlite3.Error:
        log.warning("rate limiter unavailable for event=%s", event)
        return None
    if not wait:
        return None
    audit(event, "rate_limited", None)
    return jsonify(error="too many requests, try again later"), 429, {"Retry-After": str(wait)}


@app.before_request
def guard():
    origin = request.headers.get("Origin")
    if request.method in ("POST", "PUT", "DELETE"):
        if origin is None and "session" in request.cookies:
            return jsonify(error="origin header required"), 403
        if origin is not None and origin != request.host_url.rstrip("/"):
            return jsonify(error="cross-origin request refused"), 403
    if request.method == "POST" and request.path in THROTTLED_PUBLIC:
        ip = request.remote_addr or "unknown"
        return throttle(f"{request.path}:{ip}", auth.PUBLIC_LIMIT, auth.PUBLIC_WINDOW, request.path.rsplit("/", 1)[1])
    if request.path.startswith("/api/") and request.path not in PUBLIC:
        g.user = current_user()
        if g.user is None:
            return jsonify(error="login required"), 401
        if request.method in ("POST", "PUT", "DELETE"):
            return throttle(f"write:{g.user[0]}", auth.WRITE_LIMIT, auth.WRITE_WINDOW, "write")


def owns(cid):
    """Admin owns everything; a user owns only the customer on their row (exact id match)."""
    return bool(g.user[3]) or (g.user[4] is not None and str(cid) == str(g.user[4]))


def not_found():
    return jsonify(error="not found"), 404


def admin_only(view):
    @functools.wraps(view)
    def wrapper(*a, **kw):
        return view(*a, **kw) if g.user[3] else (jsonify(error="admin only"), 403)
    return wrapper


def own_route(rid):
    rows = query("SELECT CustomerID FROM Routes WHERE RouteID=?", (rid,))
    return bool(g.user[3]) or (bool(rows) and owns(rows[0]["CustomerID"]))


@app.post("/api/login")
def login():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    keys = auth.login_keys(d.get("email"), request.remote_addr or "unknown")
    wait = auth.blocked_for(db(), keys)
    if wait:
        audit("login", "blocked", d.get("email"))
        return jsonify(error="too many attempts, try again later"), 429, {"Retry-After": str(wait)}
    user = auth.authenticate(db(), d.get("email"), d.get("password"))
    if not user:
        auth.record_failure(db(), keys)
        audit("login", "failed", d.get("email"))
        return jsonify(error="invalid email or password"), 401
    auth.clear_failures(db(), keys[1:])
    audit("login", "ok", user[1])
    revoked = db().execute("SELECT SessionsRevokedAt FROM Users WHERE UserID=?", (user[0],)).fetchone()[0]
    session.clear()
    session["uid"], session["iat"], session.permanent = user[0], auth.session_iat(revoked), True
    return jsonify(who(user))


@app.post("/api/logout")
def logout():
    if not request.is_json:
        return jsonify(error="JSON content type is required"), 415
    user = current_user()
    if user:
        auth.revoke_sessions(db(), user[0])  # every session of this user ends, like the Worker
        db().commit()
    audit("logout", "ok", user[1] if user else None)
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    user = current_user()
    return jsonify(who(user)) if user else (jsonify(error="login required"), 401)


@app.post("/api/signup")
def signup():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    try:
        auth.create_user(db(), d.get("email"), d.get("password"))
    except auth.NotInvited as e:
        audit("signup", "not_invited", d.get("email"))
        return jsonify(error=str(e)), 403
    except auth.Duplicate as e:
        audit("signup", "duplicate", d.get("email"))
        return jsonify(error=str(e)), 409
    except auth.AuthError as e:
        audit("signup", "invalid", d.get("email"))
        return jsonify(error=str(e)), 400
    audit("signup", "ok", d.get("email"))
    return jsonify(ok=True)


@app.post("/api/reset")
def reset():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    try:
        auth.reset_password(db(), d.get("email"), d.get("token"), d.get("password"))
    except auth.AuthError as e:
        audit("reset", "failed", d.get("email"))
        return jsonify(error=str(e)), 400
    audit("reset", "ok", d.get("email"))
    return jsonify(ok=True)


@app.get("/api/columns")
def columns():
    return jsonify(COLS)


@app.get("/api/versions")
def versions():
    where, args = ("", ()) if g.user[3] else (" WHERE CustomerID=?", (g.user[4],))
    return jsonify([r["SourceSet"] for r in query("SELECT DISTINCT SourceSet FROM Routes" + where, args)])  # noqa: S608 - where is built from constants and ?


@app.get("/api/customers")
def customers():
    where, args = ("", ()) if g.user[3] else (" WHERE CustomerID=?", (g.user[4],))
    return jsonify(query("SELECT * FROM Customers" + where + " ORDER BY CustomerCache", args))  # noqa: S608 - where is built from constants and ?


@app.post("/api/customers")
@admin_only
def add_customer():
    name = customer_name()
    if name is None:
        return bad("name must be 1-100 characters")
    try:
        cur = run("INSERT INTO Customers(CustomerCache) VALUES (?)", (name,))
    except sqlite3.IntegrityError:
        return jsonify(error="customer already exists"), 409
    audit_change("customer_add", f"id={cur.lastrowid}")
    return jsonify(id=cur.lastrowid)


@app.put("/api/customers/<int:cid>")
@admin_only
def rename_customer(cid):
    name = customer_name()
    if name is None:
        return bad("name must be 1-100 characters")
    try:
        cur = run("UPDATE Customers SET CustomerCache=? WHERE CustomerID=?", (name, cid))
    except sqlite3.IntegrityError:
        return jsonify(error="customer already exists"), 409
    if not cur.rowcount:
        return jsonify(error="customer not found"), 404
    audit_change("customer_rename", f"id={cid}")
    return jsonify(ok=True)


@app.delete("/api/customers/<int:cid>")
@admin_only
def delete_customer(cid):
    with db() as con:  # one transaction: routes and customer go together or not at all
        gone = con.execute("DELETE FROM Routes WHERE CustomerID=?", (cid,)).rowcount
        cur = con.execute("DELETE FROM Customers WHERE CustomerID=?", (cid,))
    if not cur.rowcount:
        return jsonify(error="customer not found"), 404
    audit_change("customer_delete", f"id={cid} routes={gone}")
    return jsonify(ok=True)


@app.get("/api/routes")
def routes():
    cid = request.args["customer_id"]
    return jsonify(route_rows(cid, request.args["version"])) if owns(cid) else not_found()


@app.post("/api/routes")
def add_route():
    d = json_object()
    if d is None:
        return bad("JSON object body is required")
    for key in ("CustomerID", "SourceSet"):
        if key not in d:
            return bad(f"{key} is required")
    if not (isinstance(d["SourceSet"], str) and SET_NAME.fullmatch(d["SourceSet"])):
        return bad("SourceSet is invalid")
    if not owns(d["CustomerID"]):
        return not_found()
    try:
        vals = values(d)
    except ValueError as e:
        return bad(str(e))
    cid = to_int(d["CustomerID"])
    if cid is None or not query("SELECT 1 FROM Customers WHERE CustomerID=?", (cid,)):
        return jsonify(error="customer not found"), 404
    if query("SELECT COUNT(*) n FROM Routes WHERE CustomerID=?", (cid,))[0]["n"] >= MAX_ROUTES_PER_CUSTOMER:
        return jsonify(error=f"route limit reached ({MAX_ROUTES_PER_CUSTOMER} per customer)"), 409
    run(INSERT, vals + [cid, d["SourceSet"], "ui", 0])
    audit_change("route_add", f"customer={d['CustomerID']}")
    return jsonify(ok=True)


@app.put("/api/routes/<int:rid>")
def update_route(rid):
    if not own_route(rid):
        return not_found()
    d = json_object()
    if d is None:
        return bad("JSON object body is required")
    try:
        vals = values(d)
    except ValueError as e:
        return bad(str(e))
    run(UPDATE, vals + [rid])
    audit_change("route_update", f"id={rid}")
    return jsonify(ok=True)


@app.delete("/api/routes/<int:rid>")
def delete_route(rid):
    if not own_route(rid):
        return not_found()
    run("DELETE FROM Routes WHERE RouteID=?", (rid,))
    audit_change("route_delete", f"id={rid}")
    return jsonify(ok=True)


@app.post("/api/routes/bulk_delete")
def bulk_delete():
    d = json_object() or {}
    ids = d.get("ids")
    if not isinstance(ids, list) or not 0 < len(ids) <= MAX_BULK:
        return bad(f"ids must be 1-{MAX_BULK} integers")
    if not all(type(i) is int and i > 0 for i in ids):
        return bad("ids must be positive integers")
    ids = list(dict.fromkeys(ids))
    marks = ",".join("?" * len(ids))
    if not g.user[3]:
        mine = query(f"SELECT COUNT(*) n FROM Routes WHERE CustomerID=? AND RouteID IN ({marks})", [g.user[4], *ids])  # noqa: S608 - only ? placeholders
        if mine[0]["n"] != len(ids):
            return not_found()
    run(f"DELETE FROM Routes WHERE RouteID IN ({marks})", ids)  # noqa: S608 - only ? placeholders
    audit_change("route_bulk_delete", f"count={len(ids)}")
    return jsonify(ok=True)


def csv_cell(v):
    """Text that a spreadsheet would run as a formula gets a leading quote (same rule as the Worker)."""
    t = "" if v is None else str(v)
    return "'" + t if isinstance(v, str) and t[:1] in ("=", "+", "-", "@") else t


@app.get("/api/export")
def export():
    if not owns(request.args["customer_id"]):
        return not_found()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(COLS)
    rows = route_rows(request.args["customer_id"], request.args["version"])
    w.writerows([csv_cell(r[c]) for c in COLS] for r in rows)
    audit_change("export", f"customer={request.args['customer_id']} rows={len(rows)}")
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=routes.csv"})


def debug_enabled():
    return os.environ.get("FLASK_DEBUG") == "1"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app.secret_key = auth.require_secret(os.environ)
    auth.migrate(sqlite3.connect(DB_PATH))
    app.run(debug=debug_enabled())
