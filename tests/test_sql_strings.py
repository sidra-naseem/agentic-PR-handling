"""Gate: SQL text is never built from values. Names and placeholders are the only allowed pieces.

Python: ruff S608 (ruff.toml). Worker: any template literal that holds SQL and `${` needs a `sql-ok: <why>` marker.
"""
import glob
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SQL_TEMPLATE = re.compile(r"`[^`]*\b(SELECT|INSERT|UPDATE|DELETE|WHERE)\b[^`]*\$\{", re.I)
CONCAT = re.compile(r"\"[^\"]*\b(SELECT|INSERT|UPDATE|DELETE|WHERE)\b[^\"]*\"\s*\+\s*[A-Za-z_(]", re.I)


def unmarked(source):
    """Lines that build SQL from a template or a concatenation without a sql-ok marker."""
    return [n for n, line in enumerate(source.splitlines(), 1)
            if (SQL_TEMPLATE.search(line) or CONCAT.search(line)) and "sql-ok:" not in line]


def test_the_scanner_flags_interpolated_and_concatenated_sql():
    assert unmarked("const q = `SELECT * FROM Customers WHERE Name LIKE '%${q}%'`;") == [1]
    assert unmarked('const q = "SELECT * FROM Customers WHERE Name=" + name;') == [1]
    assert unmarked("env.DB.prepare(`DELETE FROM Routes WHERE RouteID=${id}`)") == [1]


def test_the_scanner_accepts_placeholders_and_marked_lines():
    assert unmarked('env.DB.prepare("SELECT * FROM Routes WHERE RouteID=?").bind(id)') == []
    assert unmarked("const q = `SELECT 1 WHERE x IN (${marks})`; // sql-ok: placeholders only") == []
    assert unmarked("const message = `hello ${name}`;") == []


def test_no_worker_file_builds_sql_from_values_without_a_marker():
    for path in glob.glob(os.path.join(ROOT, "worker", "*.js")):
        with open(path, encoding="utf-8") as f:
            assert unmarked(f.read()) == [], path


def test_ruff_flags_string_built_sql_in_python():
    with open(os.path.join(ROOT, "ruff.toml"), encoding="utf-8") as f:
        text = f.read()
    assert re.search(r"^select = \[[^\]]*\"S608\"", text, re.M)
