"""Gate: every data route must have a test where a user of another customer is refused.

A new /api route fails this file until it is listed below with the isolation test that covers it.
"""
import inspect
import app as app_module
import test_isolation

PUBLIC = {"/api/login", "/api/logout", "/api/signup", "/api/reset", "/api/me"}
NO_OBJECT = {("GET", "/api/columns"): "returns the column list, no customer data"}
COVERED = {
    ("GET", "/api/versions"): "test_versions_are_limited_to_the_users_own_routes",
    ("GET", "/api/customers"): "test_each_user_lists_only_their_own_customer",
    ("POST", "/api/customers"): "test_users_cannot_create_rename_or_delete_customers",
    ("PUT", "/api/customers/<int:cid>"): "test_users_cannot_create_rename_or_delete_customers",
    ("DELETE", "/api/customers/<int:cid>"): "test_users_cannot_create_rename_or_delete_customers",
    ("GET", "/api/routes"): "test_own_routes_are_readable_and_foreign_ones_are_404",
    ("POST", "/api/routes"): "test_add_route_only_for_own_customer",
    ("PUT", "/api/routes/<int:rid>"): "test_update_and_delete_only_own_routes",
    ("DELETE", "/api/routes/<int:rid>"): "test_update_and_delete_only_own_routes",
    ("POST", "/api/routes/bulk_delete"): "test_bulk_delete_is_all_or_nothing",
    ("GET", "/api/export"): "test_export_follows_the_same_rule",
}


def data_routes():
    for rule in app_module.app.url_map.iter_rules():
        if rule.rule.startswith("/api/") and rule.rule not in PUBLIC:
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                yield method, rule.rule


def test_every_data_route_is_listed_with_its_isolation_test():
    unlisted = sorted(set(data_routes()) - set(COVERED) - set(NO_OBJECT))
    assert not unlisted, f"add a user-B isolation test in tests/test_isolation.py and list it here: {unlisted}"


def test_the_lists_hold_no_route_that_no_longer_exists():
    stale = sorted((set(COVERED) | set(NO_OBJECT)) - set(data_routes()))
    assert not stale, f"remove from the lists: {stale}"


def test_each_named_test_exists_and_uses_a_user_of_another_customer():
    for route, name in COVERED.items():
        fn = getattr(test_isolation, name, None)
        assert fn is not None, f"{route}: no test named {name} in tests/test_isolation.py"
        src = inspect.getsource(fn)
        assert 'world["ann"]' in src or 'world["bob"]' in src, f"{route}: {name} never uses a non-admin user"
        both = 'world["ann"]' in src and 'world["bob"]' in src
        assert "404" in src or "403" in src or both, f"{route}: {name} checks neither a refusal nor two customers' views"
