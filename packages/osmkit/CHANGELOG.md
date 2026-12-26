# Changelog

## 0.2.0 (2026-12-26)

- New tool `reachable_area`: everywhere you can get within N minutes (1 to 180) by car, bike
  or foot, as a GeoJSON polygon with its area in km² (an approximate isochrone). OSRM has no
  isochrone service, so osmkit-mcp asks one OSRM table request for the travel time to 96
  points in 16 directions, puts the edge on each ray where the time runs out (interpolated),
  and makes a second request with a better radius when the first was far too wide or every
  sample was reachable. Samples whose nearest road is far away (lakes, forests) are skipped;
  "no route" ends a ray. The `note` names directions that may reach further and a start that
  is far from any road. Also `OSM.reachable_area()` from Python.
- Shorter tool and parameter descriptions, so the twelve tools still list in under 10 KB.

## 0.1.2 (2026-12-10)

- Published to the official MCP Registry automatically on release. The registry name is now
  `io.github.srikrishnaL/osmkit-mcp` (capital L, matching the GitHub account), because the registry
  only lets this repository's release workflow publish names under the account's exact
  spelling. `server.json` and the README `mcp-name` line changed to match. No code changes.

## 0.1.1 (2026-12-09)

- `language` understands script and region subtags: `zh-Hant-TW` picks `name:zh-Hant`
  (then `name:zh-TW`, `name:zh`) instead of only `name:zh`, and tag case doesn't matter.
  Accept-Language lists such as `"sr-Latn, en;q=0.8"` now pick names by preference; before,
  a list matched no `name:*` tag at all. Only the chosen `name:*` tag is kept in `tags`.
- `search_area` takes a bounding box across the 180th meridian (west greater than east, for
  Fiji, Chukotka, the Aleutians) and searches it as two boxes, instead of rejecting it.
  `geocode(within_bbox=...)` says why such a box can't be used with Nominatim.
- README: the MCP Registry line said "listed"; it is ready to be listed, not listed yet.

## 0.1.0 (2026-12-04)

First release.

- Unofficial OpenStreetMap MCP server on the official MCP Python SDK (1.10+, 1.x, 2.x), stdio
  transport, run with `uvx osmkit-mcp`. No API key.
- Eleven read-only tools: `geocode` (optional full outline), `reverse_geocode`, `place_details`
  (Nominatim); `find_nearby`, `search_area` (inside a named area's real boundary, with the
  total count), `overpass_query` (Overpass); `route`, `travel_matrix`, `optimize_stop_order`,
  `match_gps_trace`, `snap_to_road` (OSRM).
- Results are compact GeoJSON with OpenStreetMap attribution.
- Usage policies built in: at most 1 request per second to each public server, a 24-hour
  in-memory cache, a real User-Agent with an optional contact address (`OSMKIT_EMAIL`).
- Real car, bike and foot routing by default (routing.openstreetmap.de), and a warning when
  bike or foot is asked of router.project-osrm.org, which only routes cars.
- Every endpoint configurable for self-hosted Nominatim, Overpass and OSRM, including one OSRM
  server per profile.
- Places as names, addresses or `lat,lon`; swapped coordinates are caught with a hint.
- Plain-word search (`pharmacy`, `ev charging`) as well as OSM tags, AND and OR filters.
- Errors written for the model: rate limits, blocked requests, Overpass syntax errors and
  timeouts, no route, unmatched traces.
- `osmkit-mcp check` tests each endpoint. `OSM` answers the same questions from Python.
