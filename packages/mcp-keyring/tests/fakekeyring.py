"""A keyring backend that keeps secrets in a JSON file, so tests never touch the real
keychain. Subprocesses load it through PYTHON_KEYRING_BACKEND."""

import json
import os

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class FileKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    @property
    def _path(self):
        return os.environ["FAKE_KEYRING_FILE"]

    def _load(self):
        try:
            with open(self._path) as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def get_password(self, service, username):
        return self._load().get(f"{service}\x00{username}")

    def set_password(self, service, username, password):
        data = self._load()
        data[f"{service}\x00{username}"] = password
        with open(self._path, "w") as f:
            json.dump(data, f)

    def delete_password(self, service, username):
        data = self._load()
        if data.pop(f"{service}\x00{username}", None) is None:
            raise PasswordDeleteError("not found")
        with open(self._path, "w") as f:
            json.dump(data, f)
