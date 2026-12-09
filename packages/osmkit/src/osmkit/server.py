"""The osmkit MCP server: unofficial OpenStreetMap tools for AI assistants.

Runs on the official MCP Python SDK, 1.x (``FastMCP``) or 2.x (``MCPServer``). All tools are
read-only. Results are compact GeoJSON with OpenStreetMap attribution.
"""

# No `from __future__ import annotations` here: MCP SDK 1.10 reads tool parameter
# annotations without resolving strings.
import json
from typing import Annotated, Any, Callable, List, Mapping, Optional

import anyio

from . import __version__

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as _Server

    _SERVER_INFO = {"version": __version__}
except ImportError:  # MCP Python SDK 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]

    _SERVER_INFO = {}

from mcp.types import ToolAnnotations
from pydantic import Field

from .errors import OSMError
from .osm import OSM, Settings

INSTRUCTIONS = (
    "Unofficial OpenStreetMap tools: geocoding (Nominatim), place and feature search (Overpass), "
    "routing (OSRM). Places are names, addresses or 'lat,lon' (latitude first). Results are "
    "GeoJSON ([lon, lat] order). Show the attribution when you use the data."
)

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                       openWorldHint=True)

Place = Annotated[str, Field(description="Place name, address, or 'lat,lon'")]
Profile = Annotated[str, Field(description="car, bike or foot")]
Language = Annotated[str, Field(description="Language for names: en, zh-Hant, or a list like 'sr-Latn, en' (default: local)")]
What = Annotated[str, Field(description="A word (cafe, pharmacy, ev charging) or OSM tag (shop=bakery, cuisine~pizza); "
                                        "',' = all must match, '|' = any")]
NameFilter = Annotated[str, Field(description="Only results whose name contains this text")]
Geometry = Annotated[str, Field(description="Route line detail: simplified, full or none")]


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def build_server(osm: Optional[OSM] = None, *, env: Optional[Mapping[str, str]] = None) -> Any:
    """Create the MCP server.

    Args:
        osm: The :class:`OSM` client to answer with. By default one is built from the
            environment (``OSMKIT_*``) on the first tool call.
        env: Environment to read settings from (default ``os.environ``).
    """
    state = {"osm": osm}

    def get_osm() -> OSM:
        if state["osm"] is None:
            state["osm"] = OSM(Settings.from_env(env))
        return state["osm"]

    async def run(fn: Callable[..., Any], *args: Any) -> str:
        def call() -> Any:
            return fn(get_osm(), *args)

        return _dumps(await anyio.to_thread.run_sync(call))

    srv = _Server(name="osmkit", instructions=INSTRUCTIONS, **_SERVER_INFO)

    @srv.tool(annotations=READ, structured_output=False)
    async def geocode(
        query: Annotated[str, Field(description="Address or place name, e.g. 'Brandenburger Tor, Berlin'")],
        limit: Annotated[int, Field(description="Most results (1-40)")] = 5,
        country_codes: Annotated[str, Field(description="Only these countries, ISO codes like 'de' or 'us,ca'")] = "",
        within_bbox: Annotated[str, Field(description="Only inside 'south,west,north,east'")] = "",
        outline: Annotated[bool, Field(description="Return the full outline (polygon or line) instead of a point")] = False,
        language: Language = "",
    ):
        """Find coordinates for an address or place name (Nominatim). Returns GeoJSON points
        with the full address, OSM id, category and bounding box, best match first."""
        return await run(OSM.geocode, query, limit, country_codes, within_bbox, outline, language)

    @srv.tool(annotations=READ, structured_output=False)
    async def reverse_geocode(
        lat: Annotated[float, Field(description="Latitude")],
        lon: Annotated[float, Field(description="Longitude")],
        detail: Annotated[str, Field(description="address, street, neighbourhood, suburb, city, county, state or country")] = "address",
        language: Language = "",
    ):
        """Find the address or the named area (street, city, country...) at a coordinate
        (Nominatim)."""
        return await run(OSM.reverse_geocode, lat, lon, detail, language)

    @srv.tool(annotations=READ, structured_output=False)
    async def place_details(
        osm_ids: Annotated[List[str], Field(description="OSM ids like node/123 or way/456 (the osm field of other results), up to 50")],
        language: Language = "",
    ):
        """Details of OSM objects by id: address plus extra tags such as opening hours,
        website, phone, wheelchair access and Wikidata id (Nominatim)."""
        return await run(OSM.place_details, osm_ids, language)

    @srv.tool(annotations=READ, structured_output=False)
    async def find_nearby(
        place: Place,
        what: What,
        radius_m: Annotated[float, Field(description="Search radius in meters (max 50000)")] = 500,
        limit: Annotated[int, Field(description="Most results (1-200)")] = 20,
        name: NameFilter = "",
        language: Language = "",
    ):
        """Find places or features of a kind around a place, nearest first, with distance in
        meters, address and OSM tags (Overpass). E.g. pharmacies within 1 km of an address."""
        return await run(OSM.find_nearby, place, what, radius_m, limit, name, language)

    @srv.tool(annotations=READ, structured_output=False)
    async def search_area(
        area: Annotated[str, Field(description="Named area (city, district, park, country) or bbox 'south,west,north,east'")],
        what: What,
        limit: Annotated[int, Field(description="Most results (1-500)")] = 50,
        name: NameFilter = "",
        language: Language = "",
    ):
        """Find places or features of a kind inside a city, district, park or bounding box,
        within its real boundary, with the total count (Overpass)."""
        return await run(OSM.search_area, area, what, limit, name, language)

    @srv.tool(annotations=READ, structured_output=False)
    async def overpass_query(
        query: Annotated[str, Field(description="Overpass QL; [out:json] is added if missing. End with 'out center;' or 'out geom;'")],
        limit: Annotated[int, Field(description="Most features to return (1-1000)")] = 100,
    ):
        """Run any Overpass QL query on OpenStreetMap data and get GeoJSON back. For questions
        the other tools can't express (tag combinations, relations, counts)."""
        return await run(OSM.overpass_query, query, limit)

    @srv.tool(annotations=READ, structured_output=False)
    async def route(
        waypoints: Annotated[List[str], Field(description="2-25 places in travel order (names, addresses or 'lat,lon')")],
        profile: Profile = "car",
        alternatives: Annotated[bool, Field(description="Also return alternative routes (two waypoints only)")] = False,
        steps: Annotated[bool, Field(description="Include turn-by-turn instructions")] = False,
        geometry: Geometry = "simplified",
    ):
        """Route between places by car, bike or foot (OSRM): distance, travel time, the
        route line as GeoJSON, and optional turn-by-turn steps."""
        return await run(OSM.route, waypoints, profile, alternatives, steps, geometry)

    @srv.tool(annotations=READ, structured_output=False)
    async def travel_matrix(
        origins: Annotated[List[str], Field(description="Start places (1-25)")],
        destinations: Annotated[List[str], Field(description="End places (1-25)")],
        profile: Profile = "car",
    ):
        """Travel time and distance from every origin to every destination (OSRM). E.g. which
        store is closest by car to each customer."""
        return await run(OSM.travel_matrix, origins, destinations, profile)

    @srv.tool(annotations=READ, structured_output=False)
    async def optimize_stop_order(
        stops: Annotated[List[str], Field(description="2-50 places to visit")],
        profile: Profile = "car",
        round_trip: Annotated[bool, Field(description="Return to the start at the end")] = True,
        start_at_first: Annotated[bool, Field(description="Keep the first stop as the start")] = True,
        end_at_last: Annotated[bool, Field(description="Keep the last stop as the end")] = False,
        geometry: Geometry = "simplified",
    ):
        """Find the fastest order to visit stops (a traveling-salesman trip, OSRM): visit
        order, total distance and time, and the route line."""
        return await run(OSM.optimize_stop_order, stops, profile, round_trip, start_at_first,
                         end_at_last, geometry)

    @srv.tool(annotations=READ, structured_output=False)
    async def match_gps_trace(
        points: Annotated[List[str], Field(description="2-100 GPS fixes in order, 'lat,lon' or 'lat,lon,unix_time'")],
        profile: Profile = "car",
        accuracy_m: Annotated[float, Field(description="GPS accuracy in meters (default: server's 5)")] = 0,
        geometry: Geometry = "full",
    ):
        """Snap a recorded GPS trace to the roads actually driven, walked or cycled (map
        matching, OSRM): matched line, confidence, road names, and points dropped as noise."""
        return await run(OSM.match_gps_trace, points, profile, accuracy_m, geometry)

    @srv.tool(annotations=READ, structured_output=False)
    async def snap_to_road(
        place: Place,
        profile: Profile = "car",
        candidates: Annotated[int, Field(description="How many nearby road points (1-10)")] = 1,
    ):
        """Nearest point on a road the profile can use, with the road name and how far away
        it is (OSRM)."""
        return await run(OSM.snap_to_road, place, profile, candidates)

    return srv


def check(env: Optional[Mapping[str, str]] = None, osm: Optional[OSM] = None) -> int:
    """Make one small request to each service and print what answered. Returns an exit code."""
    osm = osm or OSM(Settings.from_env(env))
    ok = True
    probes = [
        ("Nominatim", lambda: osm.reverse_geocode(52.5163, 13.3777, "city")),
        ("Overpass", lambda: osm.overpass_query("node(1);out;", 1)),
        ("OSRM", lambda: osm.snap_to_road("52.5163,13.3777")),
    ]
    urls = osm.endpoints()
    print(f"User-Agent: {osm.http.user_agent}")
    for name, probe in probes:
        try:
            probe()
            print(f"ok    {name}  {urls[name]}")
        except OSMError as err:
            ok = False
            print(f"FAIL  {name}  {urls[name]}: {err}")
    return 0 if ok else 1


def main(argv: Optional[list] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="osmkit-mcp",
                                 description="Unofficial OpenStreetMap MCP server (stdio).")
    ap.add_argument("command", nargs="?", choices=["serve", "check"], default="serve",
                    help="serve (default): run the MCP server on stdio; check: test the endpoints")
    ap.add_argument("--version", action="version", version=f"osmkit-mcp {__version__}")
    args = ap.parse_args(argv)
    if args.command == "check":
        return check()
    build_server().run()
    return 0
