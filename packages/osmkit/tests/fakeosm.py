"""A fake of the three services, close to their real JSON, so tests never touch the network."""

import json
import re
import urllib.parse

PLACES = {
    "brandenburger tor": {
        "place_id": 1, "osm_type": "way", "osm_id": 518071791, "lat": "52.5162746", "lon": "13.3777041",
        "category": "historic", "type": "monument", "importance": 0.6527, "name": "Brandenburger Tor",
        "display_name": "Brandenburger Tor, Pariser Platz, Mitte, Berlin, 10117, Deutschland",
        "address": {"road": "Pariser Platz", "suburb": "Mitte", "city": "Berlin", "postcode": "10117",
                    "country": "Deutschland", "country_code": "de"},
        "boundingbox": ["52.5161", "52.5164", "13.3775", "13.3779"],
        "geojson": {"type": "Polygon", "coordinates": [[[13.3775, 52.5161], [13.3779, 52.5161],
                                                         [13.3779, 52.5164], [13.3775, 52.5161]]]},
    },
    "tempelhofer feld": {
        "place_id": 2, "osm_type": "way", "osm_id": 27008127, "lat": "52.4730", "lon": "13.4040",
        "category": "leisure", "type": "park", "importance": 0.5, "name": "Tempelhofer Feld",
        "display_name": "Tempelhofer Feld, Tempelhof, Berlin, Deutschland",
        "address": {"city": "Berlin", "country_code": "de"},
        "boundingbox": ["52.465", "52.481", "13.390", "13.418"],
    },
    "berlin": {
        "place_id": 3, "osm_type": "relation", "osm_id": 62422, "lat": "52.5108850", "lon": "13.3989367",
        "category": "boundary", "type": "administrative", "importance": 0.85, "name": "Berlin",
        "display_name": "Berlin, Deutschland", "address": {"city": "Berlin", "country_code": "de"},
        "boundingbox": ["52.3382448", "52.6755087", "13.0883450", "13.7611609"],
        "geojson": {"type": "Polygon", "coordinates": [[[13.0 + i / 1000, 52.4] for i in range(2500)]]},
    },
    "mitte": {
        "place_id": 4, "osm_type": "node", "osm_id": 240109189, "lat": "52.52", "lon": "13.40",
        "category": "place", "type": "suburb", "name": "Mitte", "display_name": "Mitte, Berlin",
        "boundingbox": ["52.50", "52.54", "13.36", "13.42"],
    },
}

CAFES = [
    {"type": "node", "id": 102, "lat": 52.5180, "lon": 13.3800,
     "tags": {"amenity": "cafe", "name": "Kaffee Zwei", "source": "survey", "name:ja": "カフェ"}},
    {"type": "node", "id": 101, "lat": 52.5161, "lon": 13.3789,
     "tags": {"amenity": "cafe", "name": "Café Tor", "opening_hours": "Mo-Su 08:00-20:00",
              "addr:street": "Pariser Platz", "addr:housenumber": "1", "addr:postcode": "10117",
              "addr:city": "Berlin"}},
    {"type": "way", "id": 900, "center": {"lat": 52.5200, "lon": 13.3700},
     "tags": {"amenity": "cafe", "name": "Café im Park", "building": "yes"}},
]

OVERPASS_SYNTAX_ERROR = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<html><body>\n<p>The data included in this document '
    'is from www.openstreetmap.org.</p>\n<p><strong style="color:#FF0000">Error</strong>: line 1: '
    'parse error: \';\' expected - \')\' found. </p>\n</body></html>')


def _json(status, data, headers=None):
    return status, dict(headers or {}), json.dumps(data).encode()


class FakeOSM:
    """Callable transport. ``calls`` records (method, url, body) of every request."""

    def __init__(self):
        self.calls = []
        self.fail = {}  # host -> (status, body, headers)
        self.overpass_reply = None
        # Set to f(lat, lon) -> seconds (or None for no route) to answer OSRM table requests
        # from the first source by geometry instead of the fixed demo numbers.
        self.travel_time = None
        # f(lat, lon) -> meters to the nearest road (default 0).
        self.snap_distance = None

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, body.decode() if body else None, dict(headers)))
        parts = urllib.parse.urlsplit(url)
        if parts.hostname in self.fail:
            status, data, hdrs = self.fail[parts.hostname]
            if isinstance(data, Exception):
                raise data
            return status, hdrs, data if isinstance(data, bytes) else json.dumps(data).encode()
        q = dict(urllib.parse.parse_qsl(parts.query))
        if "overpass" in parts.hostname or parts.path.endswith("/interpreter"):
            return self.overpass(urllib.parse.parse_qs(body.decode())["data"][0])
        if "nominatim" in parts.hostname or parts.path.startswith(("/search", "/reverse", "/lookup")):
            return self.nominatim(parts.path, q)
        return self.osrm(parts.path, q)

    def queries(self, host_part):
        return [c for c in self.calls if host_part in c[1]]

    # --- Nominatim

    def nominatim(self, path, q):
        if path.endswith("/search"):
            text = q["q"].lower()
            hits = [dict(v) for k, v in PLACES.items() if k in text]
            for h in hits:
                if q.get("polygon_geojson") != "1":
                    h.pop("geojson", None)
            return _json(200, hits[: int(q.get("limit", 10))])
        if path.endswith("/reverse"):
            if float(q["lat"]) == 0.0:
                return _json(200, {"error": "Unable to geocode"})
            hit = dict(PLACES["brandenburger tor"])
            hit.pop("geojson")
            return _json(200, hit)
        if path.endswith("/lookup"):
            out = []
            for ref in q["osm_ids"].split(","):
                if ref == "W518071791":
                    hit = dict(PLACES["brandenburger tor"])
                    hit.pop("geojson")
                    hit["extratags"] = {"wikidata": "Q82425", "wheelchair": "yes"}
                    out.append(hit)
            return _json(200, out)
        return _json(404, {"error": "unknown"})

    # --- Overpass

    def overpass(self, ql):
        self.last_ql = ql
        if self.overpass_reply is not None:
            return _json(200, self.overpass_reply)
        if "syntax(" in ql:
            return 400, {"content-type": "text/html"}, OVERPASS_SYNTAX_ERROR.encode()
        elements = []
        if '"amenity"="cafe"' in ql or "cafe" in ql:
            elements = list(CAFES)
            if "around:" in ql:
                elements = [e for e in elements if e["id"] != 900] if "around:300" in ql else elements
        if '"name"~' in ql:
            m = re.search(r'\["name"~"([^"]+)",i\]', ql)
            pat = m.group(1).replace("\\\\", "\\")
            elements = [e for e in elements if re.search(pat, e["tags"]["name"], re.I)]
        out = []
        if "out count" in ql:
            out.append({"type": "count", "id": 0, "tags": {"nodes": str(sum(e["type"] == "node" for e in elements)),
                                                            "ways": str(sum(e["type"] == "way" for e in elements)),
                                                            "relations": "0", "total": str(len(elements))}})
        m = re.search(r"out tags center (\d+);", ql)
        limit = int(m.group(1)) if m else len(elements)
        out.extend(elements[:limit])
        return _json(200, {"version": 0.6, "generator": "Overpass API 0.7.62", "elements": out})

    # --- OSRM

    def osrm(self, path, q):
        m = re.match(r"^(?P<base>.*)/(?P<svc>route|table|trip|match|nearest)/v1/(?P<prof>[^/]+)/(?P<coords>.+)$", path)
        if not m:
            return _json(400, {"code": "InvalidUrl", "message": "URL string malformed"})
        coords = [tuple(float(x) for x in c.split(",")) for c in urllib.parse.unquote(m["coords"]).split(";")]
        svc = m["svc"]
        if any(abs(lat) < 0.001 for lon, lat in coords):
            return _json(400, {"code": "NoRoute", "message": "Impossible route between points"})
        if svc == "route":
            line = {"type": "LineString", "coordinates": [[lon, lat] for lon, lat in coords]}
            legs = [{"distance": 2500.4, "duration": 600.2, "summary": "Unter den Linden",
                     "steps": [
                         {"distance": 100, "duration": 20, "name": "Pariser Platz",
                          "maneuver": {"type": "depart", "modifier": "right"}},
                         {"distance": 2300, "duration": 560, "name": "Unter den Linden",
                          "maneuver": {"type": "turn", "modifier": "left"}},
                         {"distance": 100, "duration": 20, "name": "",
                          "maneuver": {"type": "roundabout", "exit": 2}},
                         {"distance": 0, "duration": 0, "name": "",
                          "maneuver": {"type": "arrive", "modifier": "right"}},
                     ] if q.get("steps") == "true" else []} for _ in coords[1:]]
            routes = [{"distance": 2500.4 * len(legs), "duration": 600.2 * len(legs), "legs": legs}]
            if q.get("alternatives") == "true":
                routes.append({"distance": 3100.0, "duration": 700.0, "legs": legs})
            if q.get("overview") != "false":
                for r in routes:
                    r["geometry"] = line
            return _json(200, {"code": "Ok", "routes": routes,
                               "waypoints": [{"name": "Pariser Platz", "location": [lon, lat], "distance": 3.2}
                                             for lon, lat in coords]})
        if svc == "table" and self.travel_time is not None:
            dst = [int(i) for i in q["destinations"].split(";")]
            snap = self.snap_distance or (lambda lat, lon: 0.0)
            row = [self.travel_time(coords[j][1], coords[j][0]) for j in dst]
            return _json(200, {"code": "Ok", "durations": [row],
                               "sources": [{"location": list(coords[0]), "distance": snap(coords[0][1], coords[0][0]),
                                            "name": "Start"}],
                               "destinations": [{"location": list(coords[j]), "distance": snap(coords[j][1], coords[j][0]),
                                                 "name": ""} for j in dst]})
        if svc == "table":
            src = [int(i) for i in q["sources"].split(";")]
            dst = [int(i) for i in q["destinations"].split(";")]
            dur = [[None if (i == 0 and j == dst[-1]) else 100.0 * (i + 1) + j for j in dst] for i in src]
            dist = [[None if v is None else v * 10 for v in row] for row in dur]
            return _json(200, {"code": "Ok", "durations": dur, "distances": dist})
        if svc == "trip":
            n = len(coords)
            order = [0] + list(range(n - 1, 0, -1))  # visit in reverse after the first
            wps = [{"waypoint_index": order.index(i), "trips_index": 0, "location": [c[0], c[1]],
                    "name": ""} for i, c in enumerate(coords)]
            trip = {"distance": 9000.0, "duration": 1800.0,
                    "geometry": {"type": "LineString", "coordinates": [[c[0], c[1]] for c in coords]}}
            return _json(200, {"code": "Ok", "waypoints": wps, "trips": [trip]})
        if svc == "match":
            tps = []
            for i, (lon, lat) in enumerate(coords):
                tps.append(None if i == 1 and len(coords) > 2 else
                           {"location": [lon + 0.00001, lat], "name": "Karl-Marx-Allee", "distance": 4.1,
                            "matchings_index": 0, "waypoint_index": i})
            return _json(200, {"code": "Ok", "tracepoints": tps, "matchings": [{
                "confidence": 0.93127, "distance": 1234.5, "duration": 300.0,
                "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lon, lat in coords]}}]})
        if svc == "nearest":
            lon, lat = coords[0]
            n = int(q.get("number", 1))
            return _json(200, {"code": "Ok", "waypoints": [
                {"location": [lon + 0.0001 * i, lat], "name": f"Street {i}", "distance": 5.5 + i}
                for i in range(n)]})
        return _json(400, {"code": "InvalidService"})


class Clock:
    """A fake monotonic clock; sleep() advances it and records the waits."""

    def __init__(self):
        self.now = 1000.0
        self.waits = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(round(seconds, 3))
        self.now += seconds
