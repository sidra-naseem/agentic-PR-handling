import sqlite3
import pytest
import app as app_module
import auth
from app import COLS

PW = "made-up user passphrase"


def sql(statement, args=()):
    con = sqlite3.connect(app_module.DB_PATH)
    rows = con.execute(statement, args).fetchall()
    con.commit()
    return rows


def user_client(email):
    c = app_module.app.test_client()
    assert c.post("/api/login", json={"email": email, "password": PW}).status_code == 200
    return c


@pytest.fixture
def world(client):
    """Customer 1 (Acme) has routes 1, 2; customer 2 (Beta) gets copies as routes 3, 4 in set 'other'."""
    cols = ",".join(COLS)
    sql(f"INSERT INTO Routes ({cols},CustomerID,SourceSet,SourceFile,SourceRow)"
        f" SELECT {cols},2,'other','copy',0 FROM Routes WHERE CustomerID=1")
    auth.add_user(app_module.DB_PATH, "ann@example.com", PW, 1)
    auth.add_user(app_module.DB_PATH, "bob@example.com", PW, 2)
    auth.make_admin(app_module.DB_PATH, "boss@example.com", PW)
    return {n: user_client(f"{n}@example.com") for n in ("ann", "bob", "boss")}


def route_ids(cid):
    return [r[0] for r in sql("SELECT RouteID FROM Routes WHERE CustomerID=? ORDER BY RouteID", (cid,))]


def test_each_user_lists_only_their_own_customer(world):
    assert [c["CustomerID"] for c in world["ann"].get("/api/customers").get_json()] == [1]
    assert [c["CustomerID"] for c in world["bob"].get("/api/customers").get_json()] == [2]
    assert [c["CustomerID"] for c in world["boss"].get("/api/customers").get_json()] == [1, 2]


def test_versions_are_limited_to_the_users_own_routes(world):
    assert world["ann"].get("/api/versions").get_json() == ["updated"]
    assert world["bob"].get("/api/versions").get_json() == ["other"]
    assert sorted(world["boss"].get("/api/versions").get_json()) == ["other", "updated"]


def test_own_routes_are_readable_and_foreign_ones_are_404(world):
    ok = world["ann"].get("/api/routes?customer_id=1&version=updated")
    assert ok.status_code == 200 and len(ok.get_json()) == 2
    bad = world["ann"].get("/api/routes?customer_id=2&version=other")
    assert bad.status_code == 404 and "Origin" not in bad.get_data(as_text=True)
    assert world["boss"].get("/api/routes?customer_id=2&version=other").status_code == 200


def test_foreign_and_nonexistent_customers_look_the_same(world):
    a = world["ann"].get("/api/routes?customer_id=2&version=other")
    b = world["ann"].get("/api/routes?customer_id=999&version=other")
    assert (a.status_code, a.get_data()) == (b.status_code, b.get_data()) == (404, a.get_data())


@pytest.mark.parametrize("cid", ["01", "1 ", "1.0", "1 OR 1=1", "-1", ""])
def test_a_lookalike_customer_id_is_not_own(world, cid):
    assert world["bob"].get(f"/api/routes?customer_id={cid}&version=updated").status_code in (404, 400)


def test_estimate_and_export_follow_the_same_rule(world):
    assert world["ann"].get("/api/estimate?customer_id=1&version=updated").status_code == 200
    assert world["ann"].get("/api/estimate?customer_id=2&version=other").status_code == 404
    assert world["ann"].get("/api/export?customer_id=1&version=updated").status_code == 200
    assert world["ann"].get("/api/export?customer_id=2&version=other").status_code == 404


def test_users_cannot_create_rename_or_delete_customers(world):
    ann = world["ann"]
    assert ann.post("/api/customers", json={"name": "New"}).status_code == 403
    assert ann.put("/api/customers/1", json={"name": "Renamed"}).status_code == 403
    assert ann.delete("/api/customers/1").status_code == 403
    assert sql("SELECT CustomerCache FROM Customers ORDER BY CustomerID") == [("Acme_WH001",), ("Beta_WH002",)]
    assert route_ids(1) == [1, 2]
    assert world["boss"].post("/api/customers", json={"name": "New"}).status_code == 200


def test_add_route_only_for_own_customer(world):
    body = dict.fromkeys(COLS, 1) | {c: "x" for c in app_module.STR_COLS}
    for cid, status in ((1, 200), (2, 404), ("2", 404)):
        r = world["ann"].post("/api/routes", json=body | {"CustomerID": cid, "SourceSet": "updated"})
        assert r.status_code == status
    assert len(route_ids(1)) == 3 and route_ids(2) == [3, 4]
    assert world["ann"].post("/api/routes", json=body | {"SourceSet": "updated"}).status_code == 400


def test_update_and_delete_only_own_routes(world):
    body = dict.fromkeys(COLS, 1) | {c: "changed" for c in app_module.STR_COLS}
    assert world["ann"].put("/api/routes/3", json=body).status_code == 404
    assert sql("SELECT Origin FROM Routes WHERE RouteID=3") != [("changed",)]
    assert world["ann"].put("/api/routes/1", json=body).status_code == 200
    assert sql("SELECT Origin FROM Routes WHERE RouteID=1") == [("changed",)]
    assert world["ann"].delete("/api/routes/3").status_code == 404 and route_ids(2) == [3, 4]
    assert world["ann"].delete("/api/routes/999").status_code == 404
    assert world["ann"].delete("/api/routes/1").status_code == 200 and route_ids(1) == [2]


def test_bulk_delete_is_all_or_nothing(world):
    assert world["ann"].post("/api/routes/bulk_delete", json={"ids": [1, 3]}).status_code == 404
    assert route_ids(1) == [1, 2] and route_ids(2) == [3, 4]
    assert world["ann"].post("/api/routes/bulk_delete", json={"ids": [1, 1]}).status_code == 200
    assert route_ids(1) == [2]
    assert world["boss"].post("/api/routes/bulk_delete", json={"ids": [3, 4]}).status_code == 200


def test_admin_keeps_full_access(world):
    assert world["boss"].put("/api/customers/2", json={"name": "Beta2"}).status_code == 200
    assert world["boss"].delete("/api/routes/3").status_code == 200


def test_a_user_without_a_customer_sees_nothing(client):
    sql("INSERT INTO Users(Email, PasswordHash) VALUES ('orphan@example.com', ?)", (auth.hash_password(PW),))
    c = user_client("orphan@example.com")
    assert c.get("/api/customers").get_json() == [] and c.get("/api/versions").get_json() == []
    assert c.get("/api/routes?customer_id=1&version=updated").status_code == 404
