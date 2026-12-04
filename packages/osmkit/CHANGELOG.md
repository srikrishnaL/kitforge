# Changelog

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
