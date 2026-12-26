"""End-to-end tests through a real MCP Python SDK server and in-memory client.

They run with whichever SDK is installed: 1.x (FastMCP) or 2.x (MCPServer).
"""

import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager

import pytest
from fakeosm import Clock, FakeOSM
from mcptest import assert_lint_clean

from osmkit import OSM, Settings
from osmkit.server import build_server, check, main

try:  # SDK 2.x
    from mcp import Client

    V2 = True
except ImportError:  # SDK 1.x
    from mcp.shared.memory import create_connected_server_and_client_session

    V2 = False

TOOLS = {"geocode", "reverse_geocode", "place_details", "find_nearby", "search_area",
         "overpass_query", "route", "travel_matrix", "reachable_area", "optimize_stop_order", "match_gps_trace",
         "snap_to_road"}


@asynccontextmanager
async def connect(srv):
    if V2:
        async with Client(srv) as c:
            yield c
    else:
        async with create_connected_server_and_client_session(srv._mcp_server) as c:
            yield c


def fake_osm(fake=None, **settings):
    clock = Clock()
    return OSM(Settings(**settings), transport=fake or FakeOSM(), clock=clock, sleep=clock.sleep)


def call(srv, name, args=None):
    async def go():
        async with connect(srv) as c:
            return await c.call_tool(name, args or {})

    return asyncio.run(go())


def list_tools(srv):
    async def go():
        async with connect(srv) as c:
            return (await c.list_tools()).tools

    return asyncio.run(go())


def is_error(result):
    return result.is_error if V2 else result.isError


def as_dict(tool):
    return tool.model_dump(by_alias=True, exclude_none=True)


def test_tools_are_read_only_and_listed():
    tools = list_tools(build_server(fake_osm()))
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        ann = t.annotations
        assert (getattr(ann, "read_only_hint", None) or getattr(ann, "readOnlyHint", None)) is True


def test_tools_pass_mcptest_lint():
    assert_lint_clean([as_dict(t) for t in list_tools(build_server(fake_osm()))], fail_on="warning")


def test_tool_list_is_small():
    """A wordy tool list costs every session tokens (openstreetmap-mcp-server#72)."""
    size = len(json.dumps([as_dict(t) for t in list_tools(build_server(fake_osm()))], separators=(",", ":")))
    assert size < 10_000, size


def test_tool_call_returns_compact_geojson():
    r = call(build_server(fake_osm()), "find_nearby", {"place": "Brandenburger Tor", "what": "cafe", "radius_m": 300})
    assert not is_error(r)
    assert len(r.content) == 1
    assert (getattr(r, "structured_content", None) or getattr(r, "structuredContent", None)) is None
    data = json.loads(r.content[0].text)
    assert data["type"] == "FeatureCollection" and data["features"][0]["properties"]["name"] == "Café Tor"
    assert "\n" not in r.content[0].text


def test_list_arguments_work():
    r = call(build_server(fake_osm()), "route", {"waypoints": ["52.5,13.4", "Tempelhofer Feld"], "profile": "bike"})
    assert not is_error(r), r.content[0].text
    assert json.loads(r.content[0].text)["profile"] == "bike"


def test_errors_reach_the_model():
    r = call(build_server(fake_osm()), "route", {"waypoints": ["Atlantis", "52.5,13.4"]})
    assert is_error(r)
    assert "No place found for 'Atlantis'" in r.content[0].text
    r = call(build_server(fake_osm()), "reverse_geocode", {"lat": 151.2, "lon": -33.8})
    assert is_error(r) and "latitude first" in r.content[0].text


def test_server_reads_settings_from_env_lazily():
    srv = build_server(env={"OSMKIT_TIMEOUT": "soon"})
    assert len(list_tools(srv)) == len(TOOLS)  # starts and lists tools anyway
    r = call(srv, "geocode", {"query": "Berlin"})
    assert is_error(r) and "OSMKIT_TIMEOUT must be a number" in r.content[0].text


def test_check_command(capsys):
    fake = FakeOSM()
    fake.fail["overpass-api.de"] = (504, b"busy", {})
    code = check(osm=fake_osm(fake, email="me@example.com"))
    out = capsys.readouterr().out
    assert code == 1
    assert "ok    Nominatim  https://nominatim.openstreetmap.org" in out
    assert "FAIL  Overpass" in out and "ok    OSRM" in out
    assert "me@example.com" in out


def test_cli_version():
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0


def test_stdio_server_starts_and_lists_tools():
    """The installed `python -m osmkit` speaks MCP over stdio (what clients run)."""
    from mcptest import MCPClient

    with MCPClient.stdio([sys.executable, "-m", "osmkit"]) as c:
        names = {t["name"] for t in c.list_tools()}
    assert names == TOOLS


def test_module_help():
    out = subprocess.run([sys.executable, "-m", "osmkit", "--help"], capture_output=True, text=True)
    assert out.returncode == 0 and "check" in out.stdout
