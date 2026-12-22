import os, sys
import pytest
import auth

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import migrate


def test_up_status_and_down_in_process(tmp_path, capsys):
    db = str(tmp_path / "t.db")
    assert migrate.main(["up", db]) == 0
    assert f"version {len(auth.MIGRATIONS)} of" in capsys.readouterr().out
    assert migrate.main(["status", db]) == 0
    assert migrate.main(["down", db, "0", "--yes"]) == 0
    assert "version 0 of" in capsys.readouterr().out


def test_down_to_a_version_that_is_not_applied_exits_1(tmp_path, capsys):
    db = str(tmp_path / "t.db")
    migrate.main(["up", db])
    assert migrate.main(["down", db, "99", "--yes"]) == 1
    assert "cannot roll back" in capsys.readouterr().err


@pytest.mark.parametrize("args", [[], ["down", "x.db", "0"], ["up"], ["status", "a", "b"]])
def test_bad_arguments_exit_2(args, capsys):
    assert migrate.main(args) == 2
    assert "usage" in capsys.readouterr().err
