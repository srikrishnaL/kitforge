"""The added tools pass `mcptest lint --fail-on info` (descriptions, schemas, annotations)."""

import os
import subprocess
import sys

import pytest

from conftest import SERVER

pytest.importorskip("mcptest")


@pytest.mark.parametrize("prefix", [[], ["--prefix", "docs_"]])
def test_added_tools_are_lint_clean(prefix):
    res = subprocess.run(
        [sys.executable, "-m", "mcptest", "lint", "--fail-on", "info", "--",
         sys.executable, "-m", "resource_tools", "proxy", "--quiet", *prefix, "--",
         sys.executable, SERVER],
        capture_output=True, text=True, timeout=60, env=dict(os.environ, NO_TOOLS="1"))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "4 tools" in res.stdout and "0 warnings" in res.stdout
