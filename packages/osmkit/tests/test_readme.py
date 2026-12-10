"""Keep the README honest: its example output, settings and tool list match the code."""

import json
import re
from pathlib import Path

import pytest

from osmkit import osm as osm_module
from osmkit import server

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()


def test_example_output_matches(osm):
    block = re.search(r"```json\n(\{\n  \"type\": \"FeatureCollection\".*?)\n```", README, re.S).group(1)
    example = json.loads(block)
    real = osm.find_nearby("Brandenburger Tor", "cafe", radius_m=300)
    for key in ("type", "center", "place", "radius_m", "total", "shown", "source", "attribution"):
        assert example[key] == real[key], key
    assert example["features"][0] == real["features"][0]


def test_every_documented_setting_is_read():
    source = Path(osm_module.__file__).read_text()
    names = set(re.findall(r"`(OSMKIT_[A-Z_]+)`", README))
    assert len(names) >= 10
    for name in names:
        if name.startswith("OSMKIT_OSRM_") and name.endswith("_URL") and name != "OSMKIT_OSRM_URL":
            assert 'f"OSMKIT_OSRM_{p.upper()}_URL"' in source
        else:
            assert f'"{name}"' in source, name


def test_every_tool_is_documented():
    tools = [t for t in re.findall(r"async def (\w+)\(", Path(server.__file__).read_text()) if t != "run"]
    assert len(tools) == 11
    for name in tools:
        assert f"| `{name}` |" in README, name


def test_unofficial_is_said_up_front():
    assert "unofficial" in README.splitlines()[0].lower()
    assert "not made or endorsed by the OpenStreetMap Foundation" in README


def test_registry_entry_matches_package():
    """The MCP Registry only accepts server.json if PyPI's README names it and versions agree."""
    tomllib = pytest.importorskip("tomllib")  # 3.11+

    entry = json.loads((ROOT / "server.json").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    # The release workflow publishes with GitHub OIDC, which grants exactly io.github.srikrishnaL/*.
    assert entry["name"].startswith("io.github.srikrishnaL/")
    assert re.search(rf"<!-- mcp-name: {re.escape(entry['name'])} -->", README)
    assert len(entry["description"]) <= 100
    (package,) = entry["packages"]
    assert package["identifier"] == project["name"]
    assert entry["version"] == package["version"] == project["version"]
    for var in package["environmentVariables"]:
        assert f"`{var['name']}`" in README, var["name"]


def test_version_matches_changelog():
    from osmkit import __version__

    assert f"## {__version__} " in (ROOT / "CHANGELOG.md").read_text()
