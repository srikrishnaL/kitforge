import subprocess
import sys

import pytest

from longcall import __version__
from longcall.cli import main


def run(*args):
    return subprocess.run([sys.executable, "-m", "longcall", *args], capture_output=True,
                          text=True, timeout=30)


def test_version():
    res = run("--version")
    assert res.returncode == 0 and res.stdout.strip() == f"longcall {__version__}"


@pytest.mark.parametrize("args, message", [
    (["proxy"], "needs the server command after --"),
    (["proxy", "--timeout", "0", "--", "x"], "must be more than 0 seconds"),
    (["proxy", "--timeout", "soon", "--", "x"], "not a number of seconds"),
    (["proxy", "--tool", "export", "--", "x"], "NAME=SECONDS or NAME=off"),
    (["proxy", "--tool", "=5", "--", "x"], "NAME=SECONDS or NAME=off"),
    (["proxy", "--tool", "export=-1", "--", "x"], "must be more than 0 seconds"),
    (["proxy", "--keep", "0", "--", "x"], "--keep must be at least 1"),
    (["proxy", "--mode", "later", "--", "x"], "invalid choice"),
    (["proxy", "--log", "/no/such/dir/x.log", "--", "x"], "can't open"),
])
def test_bad_arguments(args, message, capsys):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_tool_specs_are_parsed(monkeypatch):
    seen = {}

    def fake_run(command, **options):
        seen.update(options, command=command)
        return 0

    monkeypatch.setattr("longcall.proxy.run", fake_run)
    assert main(["proxy", "--tool", "export=OFF", "--tool", "a=b=2.5", "--wait", "9",
                 "--", "srv", "--flag"]) == 0
    assert seen["command"] == ["srv", "--flag"]
    assert seen["tools"] == {"export": None, "a=b": 2.5}
    assert seen["timeout"] == 50.0 and seen["wait"] == 9.0 and seen["mode"] == "background"
