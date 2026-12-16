import re


def test_header_is_green(client):
    css = client.get("/style.css").get_data(as_text=True)
    rule = re.search(r"h1\s*\{([^}]*)\}", css)
    assert rule and "color: #005000" in rule.group(1)
