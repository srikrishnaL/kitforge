# osmkit (osmkit-mcp) outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after osmkit-mcp
0.1.0 is on PyPI (https://pypi.org/project/osmkit-mcp/), and check each issue is still open.

Keep the tone helpful: answer the question first, mention osmkit-mcp second, and say it is
unofficial and yours.

## modbender/skill-library-mcp#40 (bike and foot routes are car routes)

https://github.com/modbender/skill-library-mcp/issues/40 (open on 2026-12-04)

> The cause is the host: router.project-osrm.org loads only the car profile and ignores the
> profile segment in the URL. The FOSSGIS servers behind openstreetmap.org's directions have
> one server per profile, with the same OSRM API:
> `https://routing.openstreetmap.de/routed-foot/route/v1/driving/{lon},{lat};{lon},{lat}`
> (and `routed-bike`, `routed-car`). Their usage policy asks for at most 1 request per second
> and a real User-Agent. I hit the same problem in an MCP server I maintain,
> [osmkit-mcp](https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit) (unofficial,
> MIT), which now uses those servers by default and warns when bike or foot is asked of the
> demo host, in case that is useful as a reference.

## NousResearch/hermes-agent#158494 (maps skill: walking and cycling give car times)

https://github.com/NousResearch/hermes-agent/issues/158494 (open, no replies on 2026-12-09).
Same cause as skill-library-mcp#40. Answer the fix first; the link is optional.

> The fix can stay inside `maps_client.py`: keep the OSRM API, but pick the host by profile.
> The FOSSGIS servers behind openstreetmap.org's directions run one OSRM per profile:
> `https://routing.openstreetmap.de/routed-foot/route/v1/driving/...` for walking,
> `routed-bike` for cycling and `routed-car` for driving (the path segment after `v1/` is
> ignored there too, so the host decides). Their policy asks for at most 1 request per second
> and a real User-Agent. For the Bangkok example that gives about an hour on foot instead of
> 8.5 minutes. I ran into the same thing in
> [osmkit-mcp](https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit) (an
> unofficial OpenStreetMap MCP server I maintain, MIT), which uses those servers by default,
> in case it's useful as a reference.

## jagan-shanmugam/open-streetmap-mcp#5 (search_category 400 error)

https://github.com/jagan-shanmugam/open-streetmap-mcp/issues/5 (open, no maintainer reply,
repo last updated 2025-07-12)

> Confirming the fix suggested above works: for several values of one key the Overpass filter
> has to be a single anchored regex, `nwr["amenity"~"^(restaurant|cafe|bar)$"](s,w,n,e);`,
> not several `=` filters in one statement. Since this repo hasn't had commits since July
> 2025, for anyone who needs it working today: I published
> [osmkit-mcp](https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit), an unofficial
> OpenStreetMap MCP server (`uvx osmkit-mcp`, MIT) with `find_nearby` and `search_area` tools
> that take plain words or tags (`cafe | restaurant | bar`), plus geocoding and OSRM routing,
> and it keeps to the Nominatim 1 request/s policy.

## wiseman/osm-mcp#4 (geocode should return the outline as GeoJSON)

https://github.com/wiseman/osm-mcp/issues/4 (open)

> Nominatim gives the full shape with `polygon_geojson=1` (and `polygon_threshold=0.0001` keeps
> big outlines small), so this should be a small change here. In case it helps someone
> meanwhile: [osmkit-mcp](https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit)
> (unofficial, MIT) has `geocode(outline=true)`, which returns the polygon or line as GeoJSON
> and falls back to the center point when the outline is over 2,000 points.

## Official MCP Registry (Sri runs this, about 5 minutes)

`packages/osmkit/server.json` describes the server for https://registry.modelcontextprotocol.io.
The registry checks that the PyPI README contains `mcp-name: io.github.srikrishnal/osmkit-mcp`,
which 0.1.0 has, so publish after 0.1.0 is on PyPI:

```bash
cd packages/osmkit
mcp-publisher login github        # device-code login as srikrishnaL
mcp-publisher publish             # reads ./server.json
curl -s "https://registry.modelcontextprotocol.io/v0/servers?search=io.github.srikrishnal/osmkit-mcp"
```

## punkpeye/awesome-mcp-servers (Location Services section)

One line under `### 🗺️ Location Services`, near the top of the section. 🐍 = Python,
🏠 = runs locally, ☁️ = calls cloud services. The list asks for a Glama listing first: claim
the kitforge repo on https://glama.ai/mcp/servers and check osmkit appears.

> - [srikrishnaL/kitforge/osmkit](https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit) 🐍 ☁️ 🏠 🍎 🪟 🐧 - Unofficial OpenStreetMap server, no API key: geocoding, places nearby or inside a city's boundary, car/bike/foot routing, travel-time matrices, stop ordering and GPS map matching as GeoJSON. Follows the Nominatim/Overpass/OSRM usage policies (1 req/s, cache, attribution); works with self-hosted servers. `uvx osmkit-mcp`

PR title: `Add osmkit-mcp (unofficial OpenStreetMap: geocoding, Overpass, OSRM routing)`.

## sparkgeo/geo-mcp-servers (275 stars, geo-specific list)

Add a row to the list's OpenStreetMap / geocoding part (check the current format first):

> **osmkit-mcp** (Python, MIT, unofficial): Nominatim geocoding and reverse geocoding, Overpass
> search near a point or inside a named area's boundary, raw Overpass QL, OSRM routing (car,
> bike, foot), travel-time matrix, trip optimization and GPS map matching. GeoJSON output,
> built-in usage-policy compliance, self-hosted endpoints. https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit

## OpenStreetMap community forum (community.openstreetmap.org, "Software" category)

Title: `osmkit-mcp: an OpenStreetMap server for AI assistants that keeps to the usage policies`

> I built an unofficial MCP server (the protocol Claude, Cursor, VS Code and others use for
> tools) that answers map questions from OSM: Nominatim geocoding, Overpass searches, and OSRM
> routing, map matching and trip ordering. Most existing servers of this kind ignore the
> Nominatim policy, so I made compliance the default: 1 request per second per public server
> (not configurable lower), a 24-hour cache, an identifying User-Agent with an optional contact
> address, ODbL attribution in every result, and routing.openstreetmap.de instead of the
> car-only demo server. Every endpoint can point at a self-hosted instance. Code (MIT):
> https://github.com/srikrishnaL/kitforge/tree/main/packages/osmkit. Feedback from people who
> run these services is very welcome, especially if any default should be stricter.

## GitHub repo topics

If not already there, adding `openstreetmap` and `geocoding` to the kitforge repo topics helps
people find it.
