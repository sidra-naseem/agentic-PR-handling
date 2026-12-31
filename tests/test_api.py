import csv
import io
import sqlite3
import pytest
import app as app_module
from app import COLS, app


@pytest.fixture
def client(admin_client):
    """These tests run as a logged-in admin; test_guard.py covers the anonymous case."""
    return admin_client

Q = "customer_id=1&version=updated"


def routes(client):
    return client.get(f"/api/routes?{Q}").json


def test_columns(client):
    assert client.get("/api/columns").json == COLS


def test_versions_and_customers(client):
    assert client.get("/api/versions").json == ["updated"]
    assert [c["CustomerCache"] for c in client.get("/api/customers").json] == ["Acme_WH001", "Beta_WH002"]


def test_list_routes(client):
    assert [r["Origin"] for r in routes(client)] == ["LON", "MAN"]


def test_add_route(client):
    row = routes(client)[0] | {"Origin": "EDI", "CustomerID": 1, "SourceSet": "updated"}
    assert client.post("/api/routes", json=row).json == {"ok": True}
    assert len(routes(client)) == 3


@pytest.mark.parametrize("missing", ["CustomerID", "SourceSet"])
def test_add_route_missing_field(client, missing):
    row = routes(client)[0] | {"CustomerID": 1, "SourceSet": "updated"}
    del row[missing]
    res = client.post("/api/routes", json=row)
    assert res.status_code == 400 and missing in res.json["error"]
    assert len(routes(client)) == 2


@pytest.mark.parametrize("bad", ["", "  ", "x" * 33, "V 1", "V1;--", "V​1", "Ｖ１", 5, None])
def test_add_route_rejects_invalid_source_set(client, bad):
    row = routes(client)[0] | {"CustomerID": 1, "SourceSet": bad}
    res = client.post("/api/routes", json=row)
    assert res.status_code == 400
    assert len(routes(client)) == 2


@pytest.mark.parametrize("good", ["V1", "V2", "updated", "set-1_a.b", "x" * 32])
def test_add_route_accepts_plain_source_set(client, good):
    row = routes(client)[0] | {"CustomerID": 1, "SourceSet": good}
    assert client.post("/api/routes", json=row).status_code == 200


def test_update_route(client):
    row = routes(client)[0] | {"Origin": "BHX"}
    client.put(f"/api/routes/{row['RouteID']}", json=row)
    assert routes(client)[0]["Origin"] == "BHX"


def test_delete_route(client):
    client.delete(f"/api/routes/{routes(client)[0]['RouteID']}")
    assert len(routes(client)) == 1


def test_bulk_delete(client):
    ids = [r["RouteID"] for r in routes(client)]
    client.post("/api/routes/bulk_delete", json={"ids": ids})
    assert routes(client) == []


def test_estimate_endpoint_is_gone(client):
    assert client.get(f"/api/estimate?{Q}").status_code == 404
    assert "/api/estimate" not in [r.rule for r in app.url_map.iter_rules()]


def test_export_csv(client):
    lines = client.get(f"/api/export?{Q}").data.decode().splitlines()
    assert lines[0].startswith("Origin,Destination") and len(lines) == 3


def test_customer_crud(client):
    new = client.post("/api/customers", json={"name": "New_WH003"}).json["id"]
    client.put(f"/api/customers/{new}", json={"name": "Renamed"})
    names = [c["CustomerCache"] for c in client.get("/api/customers").json]
    assert "Renamed" in names
    client.delete(f"/api/customers/{new}")
    assert len(client.get("/api/customers").json) == 2


def test_delete_customer_removes_routes(client):
    client.delete("/api/customers/1")
    assert routes(client) == []


def test_add_route_without_json_body_is_400(client):
    res = client.post("/api/routes")
    assert res.status_code == 400 and "error" in res.json
    assert len(routes(client)) == 2


def names(client):
    return [c["CustomerCache"] for c in client.get("/api/customers").json]


BAD_NAMES = [None, [], {"name": 5}, {"name": ""}, {"name": "   "}, {"name": "x" * 101}, {}]


@pytest.mark.parametrize("body", BAD_NAMES)
def test_add_customer_rejects_bad_body(client, body):
    before = names(client)
    res = client.post("/api/customers", json=body)
    assert res.status_code == 400 and "error" in res.json
    assert names(client) == before


@pytest.mark.parametrize("body", BAD_NAMES)
def test_rename_customer_rejects_bad_body(client, body):
    before = names(client)
    assert before[0] == "Acme_WH001"
    res = client.put("/api/customers/1", json=body)
    assert res.status_code == 400 and "error" in res.json
    assert names(client) == before


def test_customer_name_is_trimmed(client):
    client.post("/api/customers", json={"name": "  Padded  "})
    assert "Padded" in names(client)


def test_duplicate_customer_name_is_409(client):
    assert client.post("/api/customers", json={"name": "Acme_WH001"}).status_code == 409
    assert client.put("/api/customers/2", json={"name": "Acme_WH001"}).status_code == 409
    assert names(client) == ["Acme_WH001", "Beta_WH002"]


def test_rename_unknown_customer_is_404(client):
    assert client.put("/api/customers/999", json={"name": "Nobody"}).status_code == 404


BAD_ROUTE_FIELDS = [("Origin", 5), ("Origin", None), ("MinAdvanceDays", "abc"), ("MinAdvanceDays", True),
                    ("MinAdvanceDays", 1.5), ("MinAdvanceDays", [1]), ("MaxAdvanceDays", None)]


@pytest.mark.parametrize("col,val", BAD_ROUTE_FIELDS)
def test_update_route_rejects_bad_field(client, col, val):
    row = routes(client)[0]
    res = client.put(f"/api/routes/{row['RouteID']}", json=row | {col: val})
    assert res.status_code == 400 and col in res.json["error"]
    assert routes(client)[0] == row


@pytest.mark.parametrize("col,val", BAD_ROUTE_FIELDS)
def test_add_route_rejects_bad_field(client, col, val):
    row = routes(client)[0] | {"CustomerID": 1, "SourceSet": "updated", col: val}
    res = client.post("/api/routes", json=row)
    assert res.status_code == 400 and col in res.json["error"]
    assert len(routes(client)) == 2


def test_update_route_rejects_missing_column_and_non_object(client):
    row = routes(client)[0]
    rid = row["RouteID"]
    assert client.put(f"/api/routes/{rid}", json={"Origin": "BHX"}).status_code == 400
    assert client.put(f"/api/routes/{rid}", json=[row]).status_code == 400
    assert client.put(f"/api/routes/{rid}").status_code == 400
    assert routes(client)[0] == row


def test_integer_strings_are_stored_as_integers(client):
    row = routes(client)[0]
    client.put(f"/api/routes/{row['RouteID']}", json=row | {"MinAdvanceDays": " 7 "})
    assert routes(client)[0]["MinAdvanceDays"] == 7


BAD_IDS = [None, {}, {"ids": "1"}, {"ids": []}, {"ids": [0]}, {"ids": [-1]}, {"ids": [True]},
           {"ids": ["1"]}, {"ids": [1.5]}, {"ids": list(range(1, 1002))}]


@pytest.mark.parametrize("body", BAD_IDS)
def test_bulk_delete_rejects_bad_body(client, body):
    assert len(routes(client)) == 2
    res = client.post("/api/routes/bulk_delete", json=body)
    assert res.status_code == 400 and "error" in res.json
    assert len(routes(client)) == 2


def test_bulk_delete_accepts_duplicate_ids(client):
    rid = routes(client)[0]["RouteID"]
    assert client.post("/api/routes/bulk_delete", json={"ids": [rid, rid]}).status_code == 200
    assert len(routes(client)) == 1


def test_failed_customer_delete_keeps_its_routes(client):
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("CREATE TRIGGER stop BEFORE DELETE ON Customers BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    con.commit()
    con.close()
    assert len(routes(client)) == 2
    assert client.delete("/api/customers/1").status_code == 500
    assert len(routes(client)) == 2 and "Acme_WH001" in names(client)


def test_delete_unknown_customer_is_404(client):
    assert client.delete("/api/customers/999").status_code == 404


@pytest.mark.parametrize("value,cell", [
    ("=SUM(1)", "'=SUM(1)"), ("+1", "'+1"), ("-x", "'-x"), ("@a", "'@a"),
    ("LON", "LON"), ("a=b", "a=b"), ("", ""), (None, ""), (-5, "-5"), (3, "3"),
])
def test_csv_cell_neutralises_formulas_like_the_worker(value, cell):
    assert app_module.csv_cell(value) == cell


def test_export_neutralises_formula_text_but_leaves_numbers(client):
    con = sqlite3.connect(app_module.DB_PATH)
    con.execute("UPDATE Routes SET Origin='=SUM(1)', Destination='@a', MinAdvanceDays=-5 WHERE RouteID=1")
    con.commit()
    con.close()
    first = list(csv.reader(io.StringIO(client.get(f"/api/export?{Q}").data.decode())))[1]
    assert first[COLS.index("Origin")] == "'=SUM(1)" and first[COLS.index("Destination")] == "'@a"
    assert first[COLS.index("MinAdvanceDays")] == "-5"
