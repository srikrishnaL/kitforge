"""allpages check against the paged test server and an unpaginated one."""

import json
import subprocess
import sys

import pytest

from allpages.check import CheckError, check, describe
from conftest import SERVER


def run(*args, env=None):
    import os

    return subprocess.run([sys.executable, "-m", "allpages", "check", *args, "--",
                           sys.executable, SERVER], capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})))


def test_check_reports_pages():
    report = check([sys.executable, SERVER])
    assert report["server"] == "paged 1.0"
    assert report["lists"]["tools/list"]["pages"] == [3, 3, 1]
    assert report["lists"]["prompts/list"]["pages"] == [3, 2]
    assert report["lists"]["resources/templates/list"]["pages"] == [1]
    text = describe(report)
    assert ("tools/list: 3 pages (3 + 3 + 1 = 7 tools). Clients that ignore nextCursor see "
            "only 3.") in text
    assert "allpages proxy will join the pages" in text


def test_check_cli_exit_codes():
    res = run()
    assert res.returncode == 1 and "tools/list: 3 pages" in res.stdout
    res = run(env={"PAGE": "100"})
    assert res.returncode == 0 and "doesn't need allpages" in res.stdout
    res = run("--json")
    assert json.loads(res.stdout)["lists"]["tools/list"]["total"] == 7


def test_check_notes_loops_and_failures():
    import os

    os.environ["LOOP"] = "1"
    try:
        report = check([sys.executable, SERVER])
    finally:
        del os.environ["LOOP"]
    assert "repeats cursor 'c1'" in report["lists"]["tools/list"]["note"]


def test_check_failures():
    with pytest.raises(CheckError, match="can't start"):
        check(["/no/such/server"])
    with pytest.raises(CheckError, match="exited"):
        check([sys.executable, "-c", "pass"])
    with pytest.raises(CheckError, match="no reply"):
        check([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)
    res = subprocess.run([sys.executable, "-m", "allpages", "check", "--", "/no/such/server"],
                         capture_output=True, text=True)
    assert res.returncode == 2 and "allpages check: can't start" in res.stderr
