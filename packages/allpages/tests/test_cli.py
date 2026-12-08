import subprocess
import sys

from allpages import __version__
from allpages.cli import main


def test_version():
    res = subprocess.run([sys.executable, "-m", "allpages", "--version"],
                         capture_output=True, text=True)
    assert res.stdout.strip() == f"allpages {__version__}"


def test_needs_a_command(capsys):
    for cmd in ("proxy", "check"):
        try:
            main([cmd])
        except SystemExit as exc:
            assert exc.code == 2
        assert "needs the server command after --" in capsys.readouterr().err


def test_bad_options(capsys):
    for argv in (["proxy", "--max-pages", "0", "--", "x"],
                 ["proxy", "--only", "tools/call", "--", "x"],
                 ["proxy", "--log", "/no/such/dir/x.log", "--", "x"],
                 ["check", "--timeout", "-1", "--", "x"]):
        try:
            main(argv)
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError(argv)


def test_missing_server_command_exit_code():
    res = subprocess.run([sys.executable, "-m", "allpages", "proxy", "--", "/no/such/server"],
                         capture_output=True, text=True, input="")
    assert res.returncode == 127 and "can't start" in res.stderr
