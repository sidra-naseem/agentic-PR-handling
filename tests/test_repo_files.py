import os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    return open(os.path.join(ROOT, name), encoding="utf-8").read()


def test_text_files_are_stored_with_lf():
    assert "* text=auto eol=lf" in read(".gitattributes")


def test_readme_names_only_commands_and_files_that_exist():
    text = read("README.md")
    for path in re.findall(r"python (?:-m )?((?:scripts/)?\w+\.py)", text):
        assert os.path.exists(os.path.join(ROOT, path)), path
    for module in re.findall(r"python -m (agents\.\w+)", text):
        assert os.path.exists(os.path.join(ROOT, *module.split("."))  + ".py"), module
    import subprocess
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    layout = text.split("## Layout", 1)[1].split("```")[1]
    for name in re.findall(r"^([\w./-]+?)[,/]?\s", layout, re.M):
        assert any(t == name or t.startswith(name + "/") for t in tracked), f"{name} is not in the repository"


def test_readme_carries_no_contact_details_or_live_data():
    text = read("README.md")
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    assert "workers.dev" not in text
