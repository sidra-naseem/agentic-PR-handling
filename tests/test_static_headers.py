import os
import app as app_module

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "_headers")
REQUIRED = ("Content-Security-Policy", "Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy",
            "Permissions-Policy")


def parse():
    """The `_headers` format: a path line, then indented `Name: value` lines. Returns {path: {name: value}}."""
    rules, current = {}, None
    with open(PATH, encoding="utf-8") as f:
        for line in f.read().splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line[0].isspace():
                current = rules.setdefault(line.strip(), {})
            else:
                name, _, value = line.strip().partition(":")
                current[name.strip()] = value.strip()
    return rules


def test_every_path_gets_all_five_security_headers():
    rules = parse()
    assert list(rules) == ["/*"]
    assert set(rules["/*"]) == set(REQUIRED)


def test_values_equal_what_flask_sends_on_every_response():
    assert parse()["/*"] == {k: app_module.SECURITY_HEADERS[k] for k in REQUIRED}


def test_no_inline_or_wildcard_sources_in_the_policy():
    csp = parse()["/*"]["Content-Security-Policy"]
    assert "unsafe-inline" not in csp and "*" not in csp and "frame-ancestors 'none'" in csp
