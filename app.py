"""Minimal cache-management API + static UI, backed by cache_data.db."""
import csv, datetime, io, os, sqlite3
import auth
from flask import Flask, Response, g, jsonify, request, session

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_data.db")
COLS = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "FlightType", "RequestedFlightType",
        "DayOfWeek", "ReturnDays", "MinAdvanceDays", "MaxAdvanceDays", "IncludeSemiDeferredFares",
        "IncludeAlternateRoutes", "IncludeCorporateFares", "IncludeBaggageOnlyFares",
        "IncludeInstantTicketingFares", "PassengerCountAdult", "PassengerCountYouth", "PassengerCountChild",
        "PassengerCountInfant", "IncludeAdditionalFareTypesNDCAPBL", "IncludeRestrictiveFareTypesNDCAPBL",
        "IncludeFlexibleFareTypesNDCAPBL", "IncludeDeferredFares", "GdsIds", "InstantSearchEnabled"]
STR_COLS = {"Origin", "Destination", "Airlines", "Cabins", "FareTypes", "DayOfWeek", "ReturnDays", "GdsIds"}

app = Flask(__name__, static_folder="static", static_url_path="")
app.config.update(MAX_CONTENT_LENGTH=1_000_000, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=auth.cookie_secure(os.environ),
                  PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=8))
INSERT = f"INSERT INTO Routes ({','.join(COLS)},CustomerID,SourceSet,SourceFile,SourceRow) VALUES ({','.join('?' * (len(COLS) + 4))})"
UPDATE = f"UPDATE Routes SET {','.join(c + '=?' for c in COLS)} WHERE RouteID=?"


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


def values(d):
    return [d[c] if c in STR_COLS else int(d[c]) for c in COLS]


def route_rows(cid, version):
    return query("SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", (cid, version))


@app.get("/")
def index():
    return app.send_static_file("index.html")


def who(row):
    return {"email": row[1], "isAdmin": bool(row[3]), "customerId": row[4]}


def current_user():
    row = db().execute("SELECT UserID, Email, PasswordHash, IsAdmin, CustomerID FROM Users WHERE UserID=?",
                       (session.get("uid"),)).fetchone() if "uid" in session else None
    return row


PUBLIC = {"/api/login", "/api/logout", "/api/signup", "/api/reset", "/api/me"}


@app.before_request
def guard():
    if request.path.startswith("/api/") and request.path not in PUBLIC:
        g.user = current_user()
        if g.user is None:
            return jsonify(error="login required"), 401


@app.post("/api/login")
def login():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    user = auth.authenticate(db(), d.get("email"), d.get("password"))
    if not user:
        return jsonify(error="invalid email or password"), 401
    session.clear()
    session["uid"], session.permanent = user[0], True
    return jsonify(who(user))


@app.post("/api/logout")
def logout():
    if not request.is_json:
        return jsonify(error="JSON content type is required"), 415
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
        return jsonify(error=str(e)), 403
    except auth.Duplicate as e:
        return jsonify(error=str(e)), 409
    except auth.AuthError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.post("/api/reset")
def reset():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    try:
        auth.reset_password(db(), d.get("email"), d.get("token"), d.get("password"))
    except auth.AuthError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.get("/api/columns")
def columns():
    return jsonify(COLS)


@app.get("/api/versions")
def versions():
    return jsonify([r["SourceSet"] for r in query("SELECT DISTINCT SourceSet FROM Routes")])


@app.get("/api/customers")
def customers():
    return jsonify(query("SELECT * FROM Customers ORDER BY CustomerCache"))


@app.post("/api/customers")
def add_customer():
    cur = run("INSERT INTO Customers(CustomerCache) VALUES (?)", (request.json["name"],))
    return jsonify(id=cur.lastrowid)


@app.put("/api/customers/<int:cid>")
def rename_customer(cid):
    run("UPDATE Customers SET CustomerCache=? WHERE CustomerID=?", (request.json["name"], cid))
    return jsonify(ok=True)


@app.delete("/api/customers/<int:cid>")
def delete_customer(cid):
    run("DELETE FROM Routes WHERE CustomerID=?", (cid,))
    run("DELETE FROM Customers WHERE CustomerID=?", (cid,))
    return jsonify(ok=True)


@app.get("/api/routes")
def routes():
    return jsonify(route_rows(request.args["customer_id"], request.args["version"]))


@app.post("/api/routes")
def add_route():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error="JSON object body is required"), 400
    for key in ("CustomerID", "SourceSet"):
        if key not in d:
            return jsonify(error=f"{key} is required"), 400
    run(INSERT, values(d) + [d["CustomerID"], d["SourceSet"], "ui", 0])
    return jsonify(ok=True)


@app.put("/api/routes/<int:rid>")
def update_route(rid):
    run(UPDATE, values(request.json) + [rid])
    return jsonify(ok=True)


@app.delete("/api/routes/<int:rid>")
def delete_route(rid):
    run("DELETE FROM Routes WHERE RouteID=?", (rid,))
    return jsonify(ok=True)


@app.post("/api/routes/bulk_delete")
def bulk_delete():
    ids = request.json["ids"]
    run(f"DELETE FROM Routes WHERE RouteID IN ({','.join('?' * len(ids))})", ids)
    return jsonify(ok=True)


@app.get("/api/estimate")
def estimate():
    """GDS calls = sum((max - min advance days) * #fare types * #return days)."""
    count = lambda s: len([x for x in s.split(",") if x.strip()]) or 1
    cid, version = request.args.get("customer_id"), request.args.get("version")
    if not cid or not version:
        return jsonify(error="customer_id and version are required"), 400
    rows = route_rows(cid, version)
    total = sum((r["MaxAdvanceDays"] - r["MinAdvanceDays"]) * count(r["FareTypes"]) * count(r["ReturnDays"]) for r in rows)
    return jsonify(calls=total)


@app.get("/api/export")
def export():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(COLS)
    w.writerows([r[c] for c in COLS] for r in route_rows(request.args["customer_id"], request.args["version"]))
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=routes.csv"})


def debug_enabled():
    return os.environ.get("FLASK_DEBUG") == "1"


if __name__ == "__main__":
    app.secret_key = auth.require_secret(os.environ)
    auth.migrate(sqlite3.connect(DB_PATH))
    app.run(debug=debug_enabled())
