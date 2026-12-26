"""osmkit: an unofficial OpenStreetMap MCP server.

Geocoding and reverse geocoding (Nominatim), searches for places and features (Overpass), and
routing, travel-time matrices, reachable areas, stop ordering and GPS trace matching (OSRM), as GeoJSON, with
the public servers' usage policies (1 request per second, caching, a real User-Agent,
attribution) built in. Not affiliated with the OpenStreetMap Foundation.
"""

__version__ = "0.2.0"

from .errors import OSMError  # noqa: E402
from .osm import OSM, Settings  # noqa: E402

__all__ = ["OSM", "OSMError", "Settings", "__version__"]
