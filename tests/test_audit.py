import logging, sqlite3
import pytest
import app as app_module
import auth

PW = "made-up user passphrase"


def events():
    con = sqlite3.connect(app_module.DB_PATH)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("SELECT * FROM AuthEvents ORDER BY EventID")]


@pytest.fixture
def users(client):
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)


def last():
    return events()[-1]


def login(client, email="ann@example.com", password=PW):
    return client.post("/api/login", json={"email": email, "password": password})


def test_login_success_and_failure_write_one_row_each(client, users):
    login(client, password="wrong passphrase!")
    login(client)
    rows = events()
    assert [(r["Event"], r["Outcome"], r["Email"]) for r in rows] == [
        ("login", "failed", "ann@example.com"), ("login", "ok", "ann@example.com")]
    assert rows[0]["IP"] == "127.0.0.1" and rows[0]["At"]


def test_blocked_login_is_recorded(client, users):
    for _ in range(5):
        login(client, password="wrong passphrase!")
    login(client)
    assert [r["Outcome"] for r in events()] == ["failed"] * 5 + ["blocked"]


def test_logout_records_who_logged_out(client, users):
    login(client)
    client.post("/api/logout", json={})
    assert (last()["Event"], last()["Outcome"], last()["Email"]) == ("logout", "ok", "ann@example.com")
    client.post("/api/logout", json={})
    assert last()["Email"] is None and len(events()) == 3


def test_signup_outcomes_are_recorded(client):
    auth.add_invite(app_module.DB_PATH, "new@example.com", 1)
    for body, outcome in (({"email": "new@example.com", "password": "short"}, "invalid"),
                          ({"email": "nobody@example.com", "password": PW}, "not_invited"),
                          ({"email": "new@example.com", "password": PW}, "ok"),
                          ({"email": "new@example.com", "password": PW}, "duplicate")):
        client.post("/api/signup", json=body)
        assert (last()["Event"], last()["Outcome"]) == ("signup", outcome)
    assert len(events()) == 4


def test_reset_outcomes_are_recorded(client, users):
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    client.post("/api/reset", json={"email": "ann@example.com", "token": "x" * 43, "password": PW})
    assert (last()["Event"], last()["Outcome"]) == ("reset", "failed")
    client.post("/api/reset", json={"email": "ann@example.com", "token": token, "password": PW})
    assert (last()["Event"], last()["Outcome"]) == ("reset", "ok")


def test_no_password_or_token_or_hash_is_ever_stored(client, users):
    secret = "a distinctive secret guess 9137"
    login(client, password=secret)
    client.post("/api/signup", json={"email": "ann@example.com", "password": secret})
    token = auth.issue_reset(app_module.DB_PATH, "ann@example.com")
    client.post("/api/reset", json={"email": "ann@example.com", "token": token, "password": secret})
    con = sqlite3.connect(app_module.DB_PATH)
    dump = str(con.execute("SELECT * FROM AuthEvents").fetchall())
    assert secret not in dump and token not in dump and "scrypt" not in dump


def test_nothing_secret_goes_to_the_log(client, users, caplog):
    secret = "a distinctive secret guess 9137"
    with caplog.at_level(logging.INFO):
        login(client, password=secret)
    assert secret not in caplog.text and "login" in caplog.text


def test_odd_input_is_stored_safely_and_bounded(client, users):
    login(client, email="x'); DROP TABLE Users;--" + "a" * 1000)
    login(client, email=12345)
    rows = events()
    assert len(rows[0]["Email"]) <= 254 and rows[1]["Email"] is None
    assert sqlite3.connect(app_module.DB_PATH).execute("SELECT COUNT(*) FROM Users").fetchone()[0] == 1


def test_a_storage_failure_does_not_break_login_or_signup(client, users):
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("DROP TABLE AuthEvents")
    con.commit()
    assert login(client).status_code == 200
    assert login(client, password="wrong passphrase!").status_code == 401
    assert client.post("/api/logout", json={}).status_code == 200


def data_events(admin_client):
    return [(e["Event"], e["Outcome"], e["Email"]) for e in events() if e["Event"] not in ("login", "logout")]


def one_route(admin_client):
    return admin_client.get("/api/routes?customer_id=1&version=updated").json[0]


def test_admin_data_changes_are_audited_with_actor_and_target(admin_client):
    before = data_events(admin_client)
    cid = admin_client.post("/api/customers", json={"name": "Audited"}).json["id"]
    admin_client.put(f"/api/customers/{cid}", json={"name": "Audited2"})
    row = one_route(admin_client)
    admin_client.put(f"/api/routes/{row['RouteID']}", json=row)
    admin_client.post("/api/routes", json=row | {"CustomerID": 1, "SourceSet": "updated"})
    admin_client.get("/api/export?customer_id=1&version=updated")
    admin_client.post("/api/routes/bulk_delete", json={"ids": [row["RouteID"]]})
    admin_client.delete(f"/api/routes/{row['RouteID'] + 1}")
    admin_client.delete(f"/api/customers/{cid}")
    new = data_events(admin_client)[len(before):]
    a = "admin@example.com"
    assert new == [("customer_add", f"ok id={cid}", a), ("customer_rename", f"ok id={cid}", a),
                   ("route_update", f"ok id={row['RouteID']}", a), ("route_add", "ok customer=1", a),
                   ("export", "ok customer=1 rows=3", a), ("route_bulk_delete", "ok count=1", a),
                   ("route_delete", f"ok id={row['RouteID'] + 1}", a), ("customer_delete", f"ok id={cid} routes=0", a)]


def test_rejected_or_failed_requests_are_not_audited_as_changes(admin_client):
    before = data_events(admin_client)
    admin_client.post("/api/customers", json={"name": ""})
    admin_client.delete("/api/customers/999")
    admin_client.post("/api/routes/bulk_delete", json={"ids": []})
    assert data_events(admin_client) == before


def test_customer_user_delete_is_audited_under_their_email(client, users):
    login(client)
    rid = client.get("/api/routes?customer_id=1&version=updated").json[0]["RouteID"]
    client.delete(f"/api/routes/{rid}")
    assert (last()["Event"], last()["Outcome"], last()["Email"]) == ("route_delete", f"ok id={rid}", "ann@example.com")


def test_audit_storage_failure_does_not_break_the_delete(admin_client):
    rid = one_route(admin_client)["RouteID"]
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("DROP TABLE AuthEvents")
    con.commit()
    con.close()
    assert admin_client.delete(f"/api/routes/{rid}").status_code == 200
    assert len(admin_client.get("/api/routes?customer_id=1&version=updated").json) == 1
