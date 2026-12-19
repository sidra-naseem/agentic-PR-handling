import re


def page(client, path):
    return client.get(path).get_data(as_text=True)


def test_login_form_exists_and_is_hidden_until_needed(client):
    html = page(client, "/")
    assert re.search(r'<section id="login" hidden>', html)
    for needle in ('id="loginForm"', 'name="email"', 'type="email"', 'name="password"', 'type="password"',
                   'id="loginError"', 'role="alert"', 'autocomplete="current-password"'):
        assert needle in html


def test_app_content_is_hidden_until_the_session_is_confirmed(client):
    html = page(client, "/")
    assert '<nav hidden>' in html and '<section id="view" hidden>' in html


def test_logout_button_and_who_label_exist(client):
    html = page(client, "/")
    assert 'id="logout"' in html and 'id="who"' in html


def test_script_shows_login_on_401_and_checks_me_first(client):
    js = page(client, "/app.js")
    assert "r.status === 401" in js and "showLogin" in js
    assert 'fetch("/api/me")' in js


def test_login_texts_are_inserted_as_text_not_html(client):
    js = page(client, "/app.js")
    for el in ("loginError", "who"):
        assert f'$("{el}").textContent' in js
        assert not re.search(rf'\$\("{el}"\)\.innerHTML', js)
    assert "innerHTML" not in "\n".join(l for l in js.splitlines() if "login" in l.lower() or "Sign" in l)


def test_login_posts_json_and_shows_busy_and_error_states(client):
    js = page(client, "/app.js")
    assert '"/api/login", { method: "POST"' in js and "Signing in" in js and "Invalid email or password" in js
    assert "disabled" in js


def test_management_tab_is_admin_only_and_empty_state_exists(client):
    js = page(client, "/app.js")
    assert "isAdmin" in js and "No customers available" in js


PAYLOAD = "<img src=x onerror=alert(1)>"


def run_esc(client, value):
    import json, shutil, subprocess
    js = page(client, "/app.js")
    line = next(l for l in js.splitlines() if l.startswith("const esc"))
    code = f"{line}\nconsole.log(esc({json.dumps(value)}))"
    return subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True).stdout.strip()


def test_esc_turns_markup_and_quotes_into_text(client):
    out = run_esc(client, PAYLOAD + "\"'&")
    assert out == "&lt;img src=x onerror=alert(1)&gt;&quot;&#39;&amp;"


def test_every_innerhtml_value_goes_through_esc(client):
    js = page(client, "/app.js")
    for needle in ("${esc(val(i))}", "${esc(txt(i))}", "${esc(c.CustomerCache)}", "${esc(r[c])}",
                   "${esc(c)}", '${esc(filters[c] || "")}', '${esc(r[c] ?? "")}'):
        assert needle in js
    assert "<td>${r[c]}" not in js and "<li>${c.CustomerCache}" not in js
