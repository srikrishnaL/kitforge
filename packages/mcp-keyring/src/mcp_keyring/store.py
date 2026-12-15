"""Read and write secrets in the OS keyring (macOS Keychain, Windows Credential Manager,
Secret Service / KWallet on Linux) through the ``keyring`` library."""

import os
from typing import Optional

DEFAULT_SERVICE = "mcp-keyring"


class KeyringUnavailable(Exception):
    """No usable keyring backend on this machine."""


def service_name(service: Optional[str] = None) -> str:
    return service or os.environ.get("MCP_KEYRING_SERVICE") or DEFAULT_SERVICE


def _keyring():
    import keyring
    from keyring.errors import NoKeyringError  # noqa: F401  (import check)

    return keyring


_HINT = ("no OS keyring is available. On Linux install and unlock a Secret Service provider "
         "(GNOME Keyring or KWallet); on a headless machine see "
         "https://github.com/srikrishnaL/kitforge/tree/main/packages/mcp-keyring#limits")


def get(entry: str, service: Optional[str] = None) -> Optional[str]:
    kr = _keyring()
    from keyring.errors import KeyringError, NoKeyringError

    try:
        return kr.get_password(service_name(service), entry)
    except NoKeyringError as e:
        raise KeyringUnavailable(_HINT) from e
    except KeyringError as e:
        raise KeyringUnavailable(f"the keyring refused to read {entry!r}: {e}") from e


def set(entry: str, secret: str, service: Optional[str] = None) -> None:  # noqa: A001
    kr = _keyring()
    from keyring.errors import KeyringError, NoKeyringError

    try:
        kr.set_password(service_name(service), entry, secret)
    except NoKeyringError as e:
        raise KeyringUnavailable(_HINT) from e
    except KeyringError as e:
        raise KeyringUnavailable(f"the keyring refused to store {entry!r}: {e}") from e


def delete(entry: str, service: Optional[str] = None) -> bool:
    """Delete an entry. Returns False if it did not exist."""
    kr = _keyring()
    from keyring.errors import KeyringError, NoKeyringError, PasswordDeleteError

    try:
        kr.delete_password(service_name(service), entry)
        return True
    except PasswordDeleteError:
        return False
    except NoKeyringError as e:
        raise KeyringUnavailable(_HINT) from e
    except KeyringError as e:
        raise KeyringUnavailable(f"the keyring refused to delete {entry!r}: {e}") from e
