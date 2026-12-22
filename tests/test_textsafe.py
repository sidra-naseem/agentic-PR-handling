import pytest
import textsafe
import app as app_module
import auth

INVISIBLE = ["a​b", "a‮b", "a⁠b", "a﻿b", "a\x00b", "a\x07b", "a\tb", "a\nb", "a b", "ab"]


@pytest.mark.parametrize("text", INVISIBLE)
def test_clean_rejects_invisible_and_control_characters(text):
    assert textsafe.clean(text) is None


@pytest.mark.parametrize("text,want", [("JFK", "JFK"), ("ＪＦＫ", "JFK"), ("ｕser＠example.com", "user@example.com"),
                                       ("Zoë – Café", "Zoë – Café"), ("", "")])
def test_clean_returns_the_nfkc_form(text, want):
    assert textsafe.clean(text) == want


def test_clean_leaves_non_strings_to_the_caller():
    assert textsafe.clean(None) is None and textsafe.clean(5) is None


@pytest.mark.parametrize("text", INVISIBLE)
def test_email_error_rejects_hidden_characters(text):
    assert auth.email_error(text.replace("a", "ann@example.com", 1)) == "a valid email is required"


def test_lookalike_email_is_the_same_account(client):
    auth.make_admin(app_module.DB_PATH, "ann@example.com", "made-up admin passphrase")
    r = client.post("/api/login", json={"email": "ａｎｎ@example.com", "password": "made-up admin passphrase"})
    assert r.status_code == 200 and r.get_json()["email"] == "ann@example.com"


def test_lookalike_signup_is_a_duplicate_not_a_second_account(client):
    auth.make_admin(app_module.DB_PATH, "ann@example.com", "made-up admin passphrase")
    r = client.post("/api/signup", json={"email": "ａｎｎ@example.com", "password": "another made-up passphrase"})
    assert r.status_code == 409


def test_invite_is_stored_in_nfkc_form(client):
    auth.add_invite(app_module.DB_PATH, "ｂｏｂ@example.com", 2)
    r = client.post("/api/signup", json={"email": "bob@example.com", "password": "another made-up passphrase"})
    assert r.status_code == 200


def test_hidden_character_email_cannot_log_in_and_counts_against_the_limit(client):
    auth.make_admin(app_module.DB_PATH, "ann@example.com", "made-up admin passphrase")
    r = client.post("/api/login", json={"email": "ann@example.com​", "password": "made-up admin passphrase"})
    assert r.status_code == 401


@pytest.mark.parametrize("col", ["Origin", "Airlines", "GdsIds"])
def test_route_text_with_hidden_characters_is_refused(admin_client, col):
    row = {c: 1 for c in app_module.COLS} | {c: "AA" for c in app_module.STR_COLS} | {col: "A​A"}
    r = admin_client.post("/api/routes", json=row | {"CustomerID": 1, "SourceSet": "updated"})
    assert r.status_code == 400 and col in r.get_json()["error"]


def test_route_text_is_stored_in_nfkc_form(admin_client):
    vals = app_module.values({c: 1 for c in app_module.COLS} | {c: "ＡＡ" for c in app_module.STR_COLS})
    assert "AA" in vals and "ＡＡ" not in vals


@pytest.mark.parametrize("name", ["Ac​me", "Acme‮", "Ac\x00me"])
def test_customer_name_with_hidden_characters_is_refused(admin_client, name):
    r = admin_client.post("/api/customers", json={"name": name})
    assert r.status_code == 400


def test_customer_name_is_stored_in_nfkc_form(admin_client):
    r = admin_client.post("/api/customers", json={"name": "ＡＣＭＥ"})
    assert r.status_code == 200
    names = [c["CustomerCache"] for c in admin_client.get("/api/customers").get_json()]
    assert "ACME" in names
