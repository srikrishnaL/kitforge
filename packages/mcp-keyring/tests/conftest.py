import json
import os
import sys
from pathlib import Path

import keyring
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from fakekeyring import FileKeyring  # noqa: E402


@pytest.fixture(autouse=True)
def fake_keyring(tmp_path, monkeypatch):
    """Every test gets an empty file-backed keyring, in-process and for subprocesses."""
    path = tmp_path / "keyring.json"
    monkeypatch.setenv("FAKE_KEYRING_FILE", str(path))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "fakekeyring.FileKeyring")
    monkeypatch.setenv("PYTHONPATH", str(HERE) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.delenv("MCP_KEYRING_SERVICE", raising=False)
    keyring.set_keyring(FileKeyring())

    class Store:
        file = path

        def put(self, entry, secret, service="mcp-keyring"):
            keyring.set_password(service, entry, secret)

        def all(self):
            return json.loads(path.read_text()) if path.exists() else {}

    return Store()
