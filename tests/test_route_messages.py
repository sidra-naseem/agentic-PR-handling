import json
import re
import shutil
import subprocess

import pytest


def page(client, path):
    return client.get(path).get_data(as_text=True)


def fail_text(client, status, data):
    js = page(client, "/app.js")
    block = re.search(r"^const failText = .*?\r?\n\r?\n", js, re.S | re.M).group(0)
    code = f"{block}\nconsole.log(JSON.stringify(failText({status}, {json.dumps(data)})))"
    out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True)
    return json.loads(out.stdout)


@pytest.mark.parametrize("status,data,expected", [
    (400, {"error": "Origin is invalid"}, "Origin is invalid"),
    (400, {}, "Check the values and try again."),
    (403, {"error": "admin only"}, "You are not allowed to do that."),
    (404, {"error": "not found"}, "That customer or route was not found."),
    (429, {"error": "too many"}, "Too many changes in a short time. Wait a minute and try again."),
    (500, {"error": "internal error"}, "The server could not complete this. Try again."),
    (503, {}, "The server could not complete this. Try again."),
    (418, {}, "Request failed (418)."),
])
def test_failure_text_is_plain_and_specific(client, status, data, expected):
    assert fail_text(client, status, data) == expected


def test_page_has_a_polite_status_line_and_an_alert_for_the_form(client):
    html = page(client, "/")
    assert re.search(r'<p id="status" role="status" aria-live="polite"', html)
    assert re.search(r'<p id="formError" role="alert"', html)


def test_messages_are_inserted_as_text_never_as_html(client):
    js = page(client, "/app.js")
    for el in ("status", "formError"):
        assert f'$("{el}").textContent' in js
        assert f'$("{el}").innerHTML' not in js


def test_api_throws_the_failure_text_for_non_ok_answers(client):
    js = page(client, "/app.js")
    assert "if (!r.ok) throw new Error(failText(r.status, data))" in js


def test_the_route_dialog_stays_open_on_error_and_blocks_a_double_submit(client):
    js = page(client, "/app.js")
    form = js[js.index("function openForm"):js.index("const editRoute")]
    assert "e.preventDefault()" in form and '$("dialog").close()' in form
    assert 'disabled = true' in form and 'disabled = false' in form
    assert '$("formError").textContent = err.message' in form
    assert "Route added." in form and "Route saved." in form


def test_delete_and_bulk_delete_report_success_and_failure(client):
    js = page(client, "/app.js")
    assert "Route deleted." in js and "routes deleted." in js
    assert js.count("say(err.message, true)") >= 2


def test_status_styles_exist_for_ok_and_error(client):
    css = page(client, "/style.css")
    assert "#status.error" in css and "#formError" in css
