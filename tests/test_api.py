import pytest
from app import COLS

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


def test_estimate(client):
    # (10-0) * 2 fare types * 3 return days + (10-0) * 1 * 1
    assert client.get(f"/api/estimate?{Q}").json == {"calls": 70}


def test_estimate_no_routes(client):
    res = client.get("/api/estimate?customer_id=2&version=updated")
    assert res.json == {"calls": 0}


@pytest.mark.parametrize("qs", ["", "customer_id=1", "version=updated"])
def test_estimate_missing_param(client, qs):
    res = client.get(f"/api/estimate?{qs}")
    assert res.status_code == 400
    assert "error" in res.json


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


def test_routes_page_returns_at_most_size_rows(client):
    rows = client.get("/api/routes/page?customer_id=1&version=updated&page=1&size=1").get_json()
    assert isinstance(rows, list) and len(rows) <= 1
