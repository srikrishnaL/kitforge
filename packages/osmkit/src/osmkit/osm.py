"""The OpenStreetMap services behind osmkit's tools: Nominatim, Overpass and OSRM.

Every method returns plain JSON-ready data (mostly GeoJSON FeatureCollections with an
``attribution`` member) and raises :class:`~osmkit.errors.OSMError` with a message meant for
the model when something is wrong.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import __version__
from .errors import OSMError
from .geo import (bbox_from_nominatim, bbox_parts, check_latlon, collection, count_positions,
                  destination, duration_text, element_feature, element_geometry, feature, haversine_m, km_text, name_filter,
                  osm_ref, overpass_counts, parse_bbox, parse_latlon, point, ring_area_m2, rnd, round_geometry,
                  tag_filters)
from .http import Http, Transport, build_user_agent, quote_coords

NOMINATIM_URL = "https://nominatim.openstreetmap.org"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
#: The FOSSGIS servers behind openstreetmap.org's directions: a real car, bike and foot
#: profile each. (router.project-osrm.org has only the car profile.)
OSRM_URL = "https://routing.openstreetmap.de/routed-{profile}"

PROFILES = {
    "car": "car", "driving": "car", "drive": "car", "auto": "car",
    "bike": "bike", "bicycle": "bike", "cycling": "bike", "cycle": "bike",
    "foot": "foot", "walking": "foot", "walk": "foot", "pedestrian": "foot", "hiking": "foot",
}
MAX_OUTLINE_POSITIONS = 2000
MAX_STEPS = 150

#: reachable_area samples DIRECTIONS rays x RINGS distances, plus the start: 97 places, under
#: OSRM's default --max-table-size of 100 (what the public servers run).
DIRECTIONS = 16
RINGS = 6
#: Straight-line speed (m/s) no trip of the profile beats on average; the first sampling radius.
REACH_SPEED = {"car": 30.0, "bike": 7.0, "foot": 1.8}
MAX_REACH_M = 300_000

_STEP_TEXT = {
    "turn": "Turn", "new name": "Continue", "continue": "Continue", "merge": "Merge",
    "on ramp": "Take the ramp", "off ramp": "Take the exit", "fork": "Keep",
    "end of road": "At the end of the road turn", "use lane": "Keep",
    "notification": "Continue",
}


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise OSMError(f"{name} must be a number, not {raw!r}.") from None


@dataclass
class Settings:
    """Where the services are and how to talk to them. See :meth:`from_env`."""

    nominatim_url: str = NOMINATIM_URL
    overpass_url: str = OVERPASS_URL
    osrm_url: str = OSRM_URL
    osrm_profile_urls: Dict[str, str] = field(default_factory=dict)
    email: str = ""
    user_agent: str = ""
    language: str = ""
    timeout: float = 30.0
    cache_ttl: float = 86400.0
    min_interval: float = 0.0

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        env = os.environ if env is None else env
        profile_urls = {}
        for p in ("car", "bike", "foot"):
            url = (env.get(f"OSMKIT_OSRM_{p.upper()}_URL") or "").strip()
            if url:
                profile_urls[p] = url
        return cls(
            nominatim_url=(env.get("OSMKIT_NOMINATIM_URL") or NOMINATIM_URL).strip(),
            overpass_url=(env.get("OSMKIT_OVERPASS_URL") or OVERPASS_URL).strip(),
            osrm_url=(env.get("OSMKIT_OSRM_URL") or OSRM_URL).strip(),
            osrm_profile_urls=profile_urls,
            email=(env.get("OSMKIT_EMAIL") or "").strip(),
            user_agent=(env.get("OSMKIT_USER_AGENT") or "").strip(),
            language=(env.get("OSMKIT_LANGUAGE") or "").strip(),
            timeout=_float(env, "OSMKIT_TIMEOUT", 30.0),
            cache_ttl=_float(env, "OSMKIT_CACHE_TTL", 86400.0),
            min_interval=_float(env, "OSMKIT_MIN_INTERVAL", 0.0),
        )


class OSM:
    """Nominatim, Overpass and OSRM behind one object.

    Args:
        settings: Endpoints and options (default: from the environment).
        transport, clock, sleep: Replace the network and time (tests).
    """

    def __init__(self, settings: Optional[Settings] = None, *, transport: Optional[Transport] = None,
                 clock: Any = None, sleep: Any = None):
        self.settings = settings or Settings.from_env()
        s = self.settings
        kw: Dict[str, Any] = {}
        if clock is not None:
            kw["clock"] = clock
        if sleep is not None:
            kw["sleep"] = sleep
        self.http = Http(build_user_agent(__version__, s.email, s.user_agent), timeout=s.timeout,
                         cache_ttl=s.cache_ttl, min_interval=s.min_interval, transport=transport, **kw)

    # --- helpers ----------------------------------------------------------------------------

    def _language(self, language: str) -> str:
        return (language or self.settings.language).strip()

    def _nominatim(self, path: str, params: Dict[str, Any], language: str = "") -> Any:
        params = dict(params)
        params.setdefault("format", "jsonv2")
        if self.settings.email:
            params["email"] = self.settings.email
        lang = self._language(language)
        if lang:
            params["accept-language"] = lang
        return self.http.get_json("Nominatim", self.settings.nominatim_url.rstrip("/") + path, params)

    def resolve(self, place: str, language: str = "") -> Tuple[float, float, str]:
        """``"lat,lon"`` or a place name (geocoded with Nominatim) to ``(lat, lon, label)``."""
        place = str(place or "").strip()
        if not place:
            raise OSMError("A place is empty. Give a place name, an address or 'lat,lon'.")
        parsed = parse_latlon(place)
        if parsed:
            return parsed[0], parsed[1], f"{rnd(parsed[0])},{rnd(parsed[1])}"
        hits = self._nominatim("/search", {"q": place, "limit": 1}, language)
        if not hits:
            raise OSMError(f"No place found for {place!r}. Try a fuller name (with the city or "
                           "country) or give 'lat,lon'.")
        hit = hits[0]
        return float(hit["lat"]), float(hit["lon"]), hit.get("display_name") or place

    def _nominatim_feature(self, hit: Dict[str, Any], outline: bool = False) -> Dict[str, Any]:
        lat, lon = float(hit["lat"]), float(hit["lon"])
        geom = point(lat, lon)
        note = None
        outline_geom = hit.get("geojson")
        if outline and isinstance(outline_geom, dict):
            if count_positions(outline_geom) <= MAX_OUTLINE_POSITIONS:
                geom = round_geometry(outline_geom)
            else:
                note = (f"Outline has more than {MAX_OUTLINE_POSITIONS} points, so only the center "
                        "is given; use bbox, or overpass_query with out geom for part of it.")
        props = {
            "name": hit.get("name"),
            "display_name": hit.get("display_name"),
            "osm": osm_ref(hit["osm_type"], hit["osm_id"]) if hit.get("osm_type") else None,
            "category": f"{hit.get('category') or hit.get('class')}={hit.get('type')}"
            if (hit.get("category") or hit.get("class")) else None,
            "address": hit.get("address"),
            "bbox": bbox_from_nominatim(hit.get("boundingbox") or []),
            "center": [rnd(lon), rnd(lat)] if geom["type"] != "Point" else None,
            "importance": round(float(hit["importance"]), 3) if hit.get("importance") is not None else None,
            "extratags": hit.get("extratags"),
            "note": note,
        }
        return feature(geom, props)

    # --- Nominatim --------------------------------------------------------------------------

    def geocode(self, query: str, limit: int = 5, country_codes: str = "", within_bbox: str = "",
                outline: bool = False, language: str = "") -> Dict[str, Any]:
        query = str(query or "").strip()
        if not query:
            raise OSMError("Give an address or place name to look up.")
        if parse_latlon(query):
            raise OSMError("That is already a coordinate; use reverse_geocode to get its address.")
        params: Dict[str, Any] = {"q": query, "limit": max(1, min(int(limit), 40)), "addressdetails": 1}
        codes = ",".join(c.strip().lower() for c in re.split(r"[,\s]+", country_codes or "") if c.strip())
        if codes:
            if not all(re.fullmatch(r"[a-z]{2}", c) for c in codes.split(",")):
                raise OSMError("country_codes are ISO 3166-1 alpha-2 codes like 'de' or 'us,ca'.")
            params["countrycodes"] = codes
        if within_bbox:
            box = parse_bbox(within_bbox, wrap=True)
            if box is None:
                raise OSMError("within_bbox is 'south,west,north,east' in degrees.")
            s, w, n, e = box
            if w > e:
                raise OSMError("within_bbox crosses the 180th meridian, which Nominatim can't search "
                               "in one box. Search each side (west to 180, -180 to east) or use "
                               "country_codes.")
            params["viewbox"] = f"{w},{n},{e},{s}"
            params["bounded"] = 1
        if outline:
            params["polygon_geojson"] = 1
            params["polygon_threshold"] = 0.0001
        hits = self._nominatim("/search", params, language) or []
        feats = [self._nominatim_feature(h, outline) for h in hits]
        note = None if feats else ("Nothing found. Check the spelling, add the city or country, or "
                                   "drop country_codes / within_bbox.")
        return collection(feats, query=query, source="Nominatim", note=note)

    def reverse_geocode(self, lat: float, lon: float, detail: str = "address",
                        language: str = "") -> Dict[str, Any]:
        check_latlon(lat, lon)
        zooms = {"address": 18, "building": 18, "street": 17, "neighbourhood": 15,
                 "neighborhood": 15, "suburb": 14, "city": 10, "county": 8, "state": 5, "country": 3}
        zoom = zooms.get(str(detail or "address").lower())
        if zoom is None:
            raise OSMError(f"detail must be one of: {', '.join(sorted(zooms))}.")
        hit = self._nominatim("/reverse", {"lat": lat, "lon": lon, "zoom": zoom, "addressdetails": 1},
                              language)
        if not isinstance(hit, dict) or hit.get("error") or "lat" not in hit:
            return collection([], query=f"{rnd(lat)},{rnd(lon)}", source="Nominatim",
                              note="No address here (open sea or no OSM data at this detail).")
        f = self._nominatim_feature(hit)
        f["properties"]["distance_m"] = round(haversine_m(lat, lon, float(hit["lat"]), float(hit["lon"])))
        return collection([f], query=f"{rnd(lat)},{rnd(lon)}", source="Nominatim")

    def place_details(self, osm_ids: Sequence[str], language: str = "") -> Dict[str, Any]:
        refs = []
        for raw in osm_ids:
            m = re.fullmatch(r"\s*(node|way|relation|n|w|r)\s*[/:]?\s*(\d+)\s*", str(raw), re.I)
            if not m:
                raise OSMError(f"{raw!r} is not an OSM id. Use node/123, way/456 or relation/789 "
                               "(as the osm field of other results).")
            refs.append(m.group(1)[0].upper() + m.group(2))
        if not refs:
            raise OSMError("Give at least one OSM id, e.g. way/123.")
        if len(refs) > 50:
            raise OSMError("At most 50 OSM ids at a time.")
        hits = self._nominatim("/lookup", {"osm_ids": ",".join(refs), "addressdetails": 1,
                                           "extratags": 1, "namedetails": 0}, language) or []
        feats = [self._nominatim_feature(h) for h in hits]
        found = {f["properties"].get("osm") for f in feats}
        missing = [osm_ref(r[0], r[1:]) for r in refs if osm_ref(r[0], r[1:]) not in found]
        note = f"Not found in Nominatim: {', '.join(missing)}." if missing else None
        return collection(feats, source="Nominatim", note=note)

    # --- Overpass ---------------------------------------------------------------------------

    def _overpass(self, ql: str) -> Dict[str, Any]:
        data = self.http.post_form("Overpass", self.settings.overpass_url, {"data": ql})
        if not isinstance(data, dict):
            raise OSMError("Overpass sent an unexpected reply.")
        remark = str(data.get("remark") or "")
        if re.search(r"runtime error|timed out|out of memory", remark, re.I):
            raise OSMError(f"Overpass stopped the query: {remark.strip()[:300]}. Use a smaller "
                           "radius or area, or a narrower tag filter.")
        return data

    def find_nearby(self, place: str, what: str, radius_m: float = 500, limit: int = 20,
                    name: str = "", language: str = "") -> Dict[str, Any]:
        lat, lon, label = self.resolve(place, language)
        radius = max(1.0, min(float(radius_m), 50000.0))
        limit = max(1, min(int(limit), 200))
        around = f"(around:{radius:g},{rnd(lat)},{rnd(lon)})"
        nf = name_filter(name)
        body = "".join(f"nwr{f}{nf}{around};" for f in tag_filters(what))
        ql = f"[out:json][timeout:25];({body})->.r;.r out count;.r out tags center 500;"
        data = self._overpass(ql)
        elements = [e for e in data.get("elements", []) if e.get("type") != "count"]
        feats = [element_feature(e, self._language(language), (lat, lon)) for e in elements]
        feats.sort(key=lambda f: f["properties"].get("distance_m", 1e12))
        counts = overpass_counts(data.get("elements", []))
        total = counts.get("total", len(feats)) if counts else len(feats)
        shown = feats[:limit]
        note = None
        if total > len(shown):
            note = (f"{total} found, the {len(shown)} nearest shown."
                    if total <= 500 else f"{total} found; showing the nearest of the first 500. "
                    "Use a smaller radius for a complete answer.")
        if not total:
            note = "Nothing found. Try a larger radius or another tag (see the what parameter)."
        return collection(shown, center={"type": "Point", "coordinates": [rnd(lon), rnd(lat)]},
                          place=label, radius_m=round(radius), total=total, shown=len(shown),
                          source="Overpass", note=note)

    def _area_clause(self, area: str, language: str) -> Tuple[str, List[str], Optional[str]]:
        """Overpass set statement + filter suffixes for ``area`` (bbox or a place name).

        A box across the 180th meridian gives two suffixes, since Overpass boxes can't wrap.
        """
        box = parse_bbox(area, wrap=True)
        if box:
            s, w, n, e = box
            return "", _box_scopes(*box), f"{s},{w},{n},{e}"
        hits = self._nominatim("/search", {"q": area, "limit": 5}, language) or []
        for hit in hits:
            if hit.get("osm_type") == "relation":
                return f"area(id:{3600000000 + int(hit['osm_id'])})->.a;", ["(area.a)"], hit.get("display_name")
            if hit.get("osm_type") == "way":
                return f"area(id:{2400000000 + int(hit['osm_id'])})->.a;", ["(area.a)"], hit.get("display_name")
        for hit in hits:
            bb = bbox_from_nominatim(hit.get("boundingbox") or [])
            if bb:
                w, s, e, n = bb
                return "", _box_scopes(s, w, n, e), f"{hit.get('display_name')} (bounding box)"
        raise OSMError(f"No area found for {area!r}. Give a city, district, park or country name, "
                       "or a bounding box 'south,west,north,east'.")

    def search_area(self, area: str, what: str, limit: int = 50, name: str = "",
                    language: str = "") -> Dict[str, Any]:
        if not str(area or "").strip():
            raise OSMError("Say which area to search.")
        setup, scopes, label = self._area_clause(str(area or "").strip(), language)
        limit = max(1, min(int(limit), 500))
        nf = name_filter(name)
        body = "".join(f"nwr{f}{nf}{scope};" for f in tag_filters(what) for scope in scopes)
        ql = f"[out:json][timeout:60];{setup}({body})->.r;.r out count;.r out tags center {limit};"
        data = self._overpass(ql)
        elements = [e for e in data.get("elements", []) if e.get("type") != "count"]
        feats = [element_feature(e, self._language(language)) for e in elements]
        counts = overpass_counts(data.get("elements", []))
        total = counts.get("total", len(feats)) if counts else len(feats)
        note = f"{total} found, {len(feats)} shown; raise limit or narrow the filter." if total > len(feats) else None
        if not total:
            note = "Nothing found in this area. Try another tag (see the what parameter)."
        return collection(feats, area=label, total=total, shown=len(feats), source="Overpass", note=note)

    def overpass_query(self, query: str, limit: int = 100, language: str = "") -> Dict[str, Any]:
        ql = str(query or "").strip()
        if not ql:
            raise OSMError("Give an Overpass QL query.")
        if re.search(r"\[\s*out\s*:\s*(xml|csv|custom|popup)", ql, re.I):
            ql = re.sub(r"\[\s*out\s*:\s*(xml|csv|custom|popup)[^\]]*\]", "[out:json]", ql, flags=re.I)
        elif not re.search(r"\[\s*out\s*:\s*json", ql, re.I):
            ql = "[out:json][timeout:25];" + ql
        statements = re.sub(r"^\s*(\[[^\]]*\]\s*)+;?", "", ql)
        if not re.search(r"\bout\b", statements):
            ql = ql.rstrip().rstrip(";") + ";out tags center;"
        limit = max(1, min(int(limit), 1000))
        data = self._overpass(ql)
        elements = data.get("elements", [])
        counts = overpass_counts(elements)
        rest = [e for e in elements if e.get("type") != "count"]
        feats = [element_feature(e, self._language(language)) for e in rest[:limit]]
        notes = []
        if len(rest) > limit:
            notes.append(f"{len(rest)} elements, first {limit} shown.")
        if any(f["geometry"] is None for f in feats):
            notes.append("Some elements have no geometry: end the query with 'out center;' "
                         "(points) or 'out geom;' (full shapes).")
        if data.get("remark"):
            notes.append(str(data["remark"]).strip()[:300])
        return collection(feats, counts=counts, total=len(rest), shown=len(feats), source="Overpass",
                          note=" ".join(notes) or None)

    # --- OSRM -------------------------------------------------------------------------------

    def _profile(self, profile: str) -> str:
        p = PROFILES.get(str(profile or "car").strip().lower())
        if not p:
            raise OSMError("profile must be car, bike or foot.")
        return p

    def _osrm(self, service: str, profile: str, points: Sequence[Tuple[float, float]],
              params: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
        base = self.settings.osrm_profile_urls.get(profile) or self.settings.osrm_url
        base = base.replace("{profile}", profile).rstrip("/")
        url = f"{base}/{service}/v1/driving/{quote_coords(points)}"
        data = self.http.get_json("OSRM", url, {k: (str(v).lower() if isinstance(v, bool) else v)
                                                for k, v in params.items()})
        if not isinstance(data, dict):
            raise OSMError("OSRM sent an unexpected reply.")
        code = data.get("code")
        if code != "Ok":
            msgs = {
                "NoRoute": "No route between these places with this profile (islands, private "
                           "roads, or a profile that can't get there).",
                "NoSegment": "A place is too far from any road this profile can use.",
                "NoMatch": "The trace could not be matched to roads; check the point order and "
                           "that the points are close to roads.",
                "NoTrips": "No trip connects all the stops.",
                "TooBig": "Too many places for this server in one request.",
                "InvalidQuery": "The routing server rejected the request.",
            }
            detail = data.get("message") or ""
            raise OSMError(f"OSRM: {msgs.get(code, code or 'error')} {detail}".strip())
        warning = None
        host = (urllib.parse.urlsplit(base).hostname or "").lower()
        if host == "router.project-osrm.org" and profile != "car":
            warning = ("router.project-osrm.org has only the car profile, so these are car "
                       "results. Leave OSMKIT_OSRM_URL unset for real bike and foot routing.")
        return data, warning

    def _resolve_all(self, places: Sequence[str], what: str, lo: int, hi: int,
                     language: str = "") -> List[Tuple[float, float, str]]:
        places = [p for p in (places or []) if str(p).strip()]
        if not lo <= len(places) <= hi:
            raise OSMError(f"Give {lo} to {hi} {what} (got {len(places)}).")
        return [self.resolve(p, language) for p in places]

    @staticmethod
    def _step(step: Dict[str, Any]) -> Dict[str, Any]:
        m = step.get("maneuver") or {}
        kind, mod = m.get("type", ""), m.get("modifier", "")
        name = step.get("name") or step.get("ref") or ""
        if kind == "depart":
            text = f"Head out on {name}" if name else "Head out"
        elif kind == "arrive":
            text = "Arrive" + (f" (destination on the {mod})" if mod in ("left", "right") else "")
        elif kind in ("roundabout", "rotary", "exit roundabout", "exit rotary", "roundabout turn"):
            exit_no = m.get("exit")
            text = "At the roundabout take " + (f"exit {exit_no}" if exit_no else "the exit")
            text += f" onto {name}" if name else ""
        else:
            verb = _STEP_TEXT.get(kind, "Continue")
            direction = {"uturn": "a U-turn", "straight": "straight"}.get(mod, mod)
            text = f"{verb} {direction}".strip() if direction else verb
            if kind == "turn" and mod == "uturn":
                text = "Make a U-turn"
            text += f" onto {name}" if name else ""
        return {"instruction": text, "distance_m": round(step.get("distance", 0)),
                "duration_s": round(step.get("duration", 0))}

    def route(self, waypoints: Sequence[str], profile: str = "car", alternatives: bool = False,
              steps: bool = False, geometry: str = "simplified", language: str = "") -> Dict[str, Any]:
        prof = self._profile(profile)
        geometry = str(geometry or "simplified").lower()
        if geometry not in ("simplified", "full", "none"):
            raise OSMError("geometry must be simplified, full or none.")
        pts = self._resolve_all(waypoints, "waypoints", 2, 25, language)
        data, warning = self._osrm("route", prof, [(p[0], p[1]) for p in pts], {
            "overview": "false" if geometry == "none" else geometry,
            "geometries": "geojson", "steps": bool(steps),
            "alternatives": bool(alternatives) and len(pts) == 2,
        })
        feats = []
        for i, r in enumerate(data.get("routes", [])):
            legs = []
            for j, leg in enumerate(r.get("legs", [])):
                entry: Dict[str, Any] = {
                    "from": pts[j][2], "to": pts[j + 1][2],
                    "distance_m": round(leg.get("distance", 0)), "duration_s": round(leg.get("duration", 0)),
                    "via": leg.get("summary") or None,
                }
                if steps:
                    all_steps = [self._step(s) for s in leg.get("steps", [])]
                    entry["steps"] = all_steps[:MAX_STEPS]
                    if len(all_steps) > MAX_STEPS:
                        entry["steps_note"] = f"{len(all_steps)} steps, first {MAX_STEPS} shown."
                legs.append({k: v for k, v in entry.items() if v is not None})
            geom = round_geometry(r.get("geometry")) if geometry != "none" else None
            feats.append(feature(geom, {
                "route": "main" if i == 0 else f"alternative {i}",
                "distance_m": round(r.get("distance", 0)), "duration_s": round(r.get("duration", 0)),
                "distance": km_text(r.get("distance", 0)), "duration": duration_text(r.get("duration", 0)),
                "legs": legs if len(legs) > 1 or steps else None,
            }))
        snapped = [{"place": p[2], "snapped_to": w.get("name") or None,
                    "location": [rnd(w["location"][0]), rnd(w["location"][1])],
                    "moved_m": round(w.get("distance", 0))}
                   for p, w in zip(pts, data.get("waypoints", []))]
        return collection(feats, profile=prof, waypoints=snapped, source="OSRM", warning=warning)

    def travel_matrix(self, origins: Sequence[str], destinations: Sequence[str], profile: str = "car",
                      language: str = "") -> Dict[str, Any]:
        prof = self._profile(profile)
        src = self._resolve_all(origins, "origins", 1, 25, language)
        dst = self._resolve_all(destinations, "destinations", 1, 25, language)
        if len(src) * len(dst) > 625 or len(src) + len(dst) > 50:
            raise OSMError("At most 50 places in all (origins plus destinations).")
        pts = [(p[0], p[1]) for p in src + dst]
        data, warning = self._osrm("table", prof, pts, {
            "sources": ";".join(str(i) for i in range(len(src))),
            "destinations": ";".join(str(len(src) + i) for i in range(len(dst))),
            "annotations": "duration,distance",
        })
        durations = data.get("durations") or []
        distances = data.get("distances") or []
        rows = []
        for i, s in enumerate(src):
            cells = []
            for j, d in enumerate(dst):
                dur = durations[i][j] if i < len(durations) and j < len(durations[i]) else None
                dist = distances[i][j] if i < len(distances) and j < len(distances[i]) else None
                cells.append({"to": d[2],
                              "duration_s": round(dur) if dur is not None else None,
                              "distance_m": round(dist) if dist is not None else None,
                              "duration": duration_text(dur) if dur is not None else "no route"})
            rows.append({"from": s[2], "to": cells})
        out = {"profile": prof, "rows": rows, "attribution": collection([])["attribution"],
               "source": "OSRM"}
        if warning:
            out["warning"] = warning
        return out

    def reachable_area(self, place: str, minutes: float = 15, profile: str = "car",
                       language: str = "") -> Dict[str, Any]:
        """The area reachable from ``place`` within ``minutes`` (an isochrone), approximated.

        OSRM has no isochrone service, so this samples 16 directions x 6 distances, asks one
        OSRM table request for the travel time to each, and puts the edge on each ray where
        the time runs out (interpolated between the last sample inside and the first outside).
        A second request refines the radius when the first one was much too wide or too short.
        """
        prof = self._profile(profile)
        try:
            minutes = float(minutes)
        except (TypeError, ValueError):
            raise OSMError("minutes must be a number.") from None
        if not 1 <= minutes <= 180:
            raise OSMError("minutes must be between 1 and 180.")
        lat, lon, label = self.resolve(place, language)
        limit = minutes * 60
        radius = min(REACH_SPEED[prof] * limit, MAX_REACH_M)
        warning = None
        reach: List[float] = []
        capped: List[bool] = []
        requests = 0
        for _ in range(2):
            reach, capped, warning, start_moved = self._reach(prof, lat, lon, limit, radius)
            requests += 1
            far = max(reach)
            if far <= 0:
                break
            if any(capped) and radius < MAX_REACH_M:
                radius = min(radius * 1.6, MAX_REACH_M)
            elif far < 0.6 * radius:
                radius = far * 1.3
            else:
                break
        if max(reach) <= 0:
            raise OSMError(f"Nothing is reachable by {prof} within {minutes:g} min of {label}: it may "
                           "be too far from a road this profile can use, or the time is too short.")
        ring = []
        for i, d in enumerate(reach):
            plat, plon = destination(lat, lon, 360.0 * i / DIRECTIONS, d) if d > 0 else (lat, lon)
            ring.append([rnd(plon, 5), rnd(plat, 5)])
        ring.append(ring[0])
        poly = {"type": "Polygon", "coordinates": [ring]}
        f = feature(poly, {
            "minutes": minutes, "profile": prof,
            "area_km2": round(ring_area_m2(ring) / 1e6, 2),
            "reach_m": {"min": round(min(reach)), "max": round(max(reach))},
        })
        notes = [f"Approximate: travel times to {DIRECTIONS * RINGS} sampled points in "
                 f"{DIRECTIONS} directions ({requests} OSRM request{'s' if requests > 1 else ''}). "
                 "Narrow reachable strips between directions are missed; check a specific place "
                 "with travel_matrix."]
        if any(capped):
            dirs = [_COMPASS[i] for i, c in enumerate(capped) if c]
            notes.append(f"Reach toward {', '.join(dirs)} may go further than shown.")
        if start_moved > 250:
            notes.append(f"The start is {round(start_moved)} m from the nearest road for {prof}.")
        return collection([f], place=label, center=point(lat, lon), profile=prof, source="OSRM",
                          note=" ".join(notes), warning=warning)

    def _reach(self, prof: str, lat: float, lon: float, limit: float,
               radius: float) -> Tuple[List[float], List[bool], Optional[str], float]:
        step = radius / RINGS
        pts = [(lat, lon)]
        for i in range(DIRECTIONS):
            for k in range(1, RINGS + 1):
                pts.append(destination(lat, lon, 360.0 * i / DIRECTIONS, step * k))
        data, warning = self._osrm("table", prof, pts, {
            "sources": "0",
            "destinations": ";".join(str(i) for i in range(1, len(pts))),
            "annotations": "duration",
        })
        times = (data.get("durations") or [[]])[0]
        snaps = data.get("destinations") or []
        start_moved = float(((data.get("sources") or [{}])[0] or {}).get("distance") or 0)
        # A sample whose nearest road is further than this is off the network (lake, forest,
        # sea): it says nothing about this ray, so it is skipped.
        off = max(step * 0.5, 150.0)
        reach, capped = [], []
        for i in range(DIRECTIONS):
            prev_d, prev_t = 0.0, 0.0
            edge: Optional[float] = None
            for k in range(1, RINGS + 1):
                j = i * RINGS + k - 1
                t = times[j] if j < len(times) else None
                moved = float((snaps[j] or {}).get("distance") or 0) if j < len(snaps) else 0.0
                if t is not None and moved > off:
                    continue
                d = step * k
                if t is not None and t <= limit:
                    prev_d, prev_t = d, float(t)
                    continue
                if t is None or t <= prev_t:
                    edge = prev_d
                else:
                    edge = prev_d + (d - prev_d) * (limit - prev_t) / (float(t) - prev_t)
                break
            reach.append(prev_d if edge is None else edge)
            capped.append(edge is None and prev_d >= radius - 1e-6)
        return reach, capped, warning, start_moved

    def optimize_stop_order(self, stops: Sequence[str], profile: str = "car", round_trip: bool = True,
                            start_at_first: bool = True, end_at_last: bool = False,
                            geometry: str = "simplified", language: str = "") -> Dict[str, Any]:
        prof = self._profile(profile)
        pts = self._resolve_all(stops, "stops", 2, 50, language)
        note = None
        if not round_trip and not (start_at_first and end_at_last):
            start_at_first = end_at_last = True
            note = "A one-way trip keeps the first and last stop fixed (an OSRM rule)."
        geometry = str(geometry or "simplified").lower()
        if geometry not in ("simplified", "full", "none"):
            raise OSMError("geometry must be simplified, full or none.")
        data, warning = self._osrm("trip", prof, [(p[0], p[1]) for p in pts], {
            "roundtrip": bool(round_trip), "source": "first" if start_at_first else "any",
            "destination": "last" if end_at_last else "any",
            "overview": "false" if geometry == "none" else geometry, "geometries": "geojson",
        })
        wps = data.get("waypoints", [])
        order = sorted(range(len(wps)), key=lambda i: wps[i].get("waypoint_index", 0))
        trip = (data.get("trips") or [{}])[0]
        geom = round_geometry(trip.get("geometry")) if geometry != "none" else None
        visit = [{"stop": i + 1, "place": pts[i][2]} for i in order]
        f = feature(geom, {"distance_m": round(trip.get("distance", 0)),
                           "duration_s": round(trip.get("duration", 0)),
                           "distance": km_text(trip.get("distance", 0)),
                           "duration": duration_text(trip.get("duration", 0))})
        return collection([f], profile=prof, order=[i + 1 for i in order], visit=visit,
                          round_trip=bool(round_trip), source="OSRM", note=note, warning=warning)

    def match_gps_trace(self, points: Sequence[str], profile: str = "car", accuracy_m: float = 0,
                        geometry: str = "full") -> Dict[str, Any]:
        prof = self._profile(profile)
        parsed = []
        for raw in points or []:
            p = parse_latlon(str(raw))
            if p is None:
                raise OSMError(f"{raw!r} is not 'lat,lon' or 'lat,lon,unix_time'.")
            parsed.append(p)
        if not 2 <= len(parsed) <= 100:
            raise OSMError(f"Give 2 to 100 GPS points (got {len(parsed)}); split longer traces.")
        params: Dict[str, Any] = {"geometries": "geojson", "overview": "false" if geometry == "none" else
                                  ("simplified" if geometry == "simplified" else "full"),
                                  "gaps": "split", "tidy": "true"}
        stamps = [p[2] for p in parsed]
        if any(s is not None for s in stamps):
            if any(s is None for s in stamps):
                raise OSMError("Give a timestamp for every point or for none.")
            ints = [int(s) for s in stamps]  # type: ignore[arg-type]
            if any(b < a for a, b in zip(ints, ints[1:])):
                raise OSMError("Timestamps must not go backwards; sort the points by time.")
            params["timestamps"] = ";".join(str(s) for s in ints)
        if accuracy_m:
            r = max(1.0, min(float(accuracy_m), 50.0))
            params["radiuses"] = ";".join(f"{r:g}" for _ in parsed)
        data, warning = self._osrm("match", prof, [(p[0], p[1]) for p in parsed], params)
        feats = []
        for i, m in enumerate(data.get("matchings", [])):
            feats.append(feature(round_geometry(m.get("geometry")) if geometry != "none" else None, {
                "matching": i, "confidence": round(float(m.get("confidence", 0)), 3),
                "distance_m": round(m.get("distance", 0)), "duration_s": round(m.get("duration", 0)),
            }))
        tracepoints = []
        dropped = []
        for i, t in enumerate(data.get("tracepoints", [])):
            if t is None:
                dropped.append(i)
                tracepoints.append(None)
                continue
            tracepoints.append({"location": [rnd(t["location"][0]), rnd(t["location"][1])],
                                "road": t.get("name") or None, "moved_m": round(t.get("distance", 0)),
                                "matching": t.get("matchings_index")})
        note = None
        if dropped:
            note = (f"{len(dropped)} point(s) left out as noise (indexes {dropped[:20]}); their "
                    "tracepoint is null.")
        return collection(feats, profile=prof, matched_points=len(parsed) - len(dropped),
                          dropped_points=len(dropped), tracepoints=tracepoints,
                          source="OSRM", note=note, warning=warning)

    def snap_to_road(self, place: str, profile: str = "car", candidates: int = 1,
                     language: str = "") -> Dict[str, Any]:
        prof = self._profile(profile)
        lat, lon, label = self.resolve(place, language)
        n = max(1, min(int(candidates), 10))
        data, warning = self._osrm("nearest", prof, [(lat, lon)], {"number": n})
        feats = [feature({"type": "Point", "coordinates": [rnd(w["location"][0]), rnd(w["location"][1])]},
                         {"road": w.get("name") or None, "distance_m": round(w.get("distance", 0))})
                 for w in data.get("waypoints", [])]
        return collection(feats, place=label, profile=prof, source="OSRM", warning=warning)

    # --- check ------------------------------------------------------------------------------

    def endpoints(self) -> Dict[str, str]:
        s = self.settings
        out = {"Nominatim": s.nominatim_url, "Overpass": s.overpass_url, "OSRM": s.osrm_url}
        for p, url in s.osrm_profile_urls.items():
            out[f"OSRM ({p})"] = url
        return out


_COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]

__all__ = ["OSM", "Settings", "PROFILES", "element_geometry"]


def _box_scopes(s: float, w: float, n: float, e: float) -> List[str]:
    return [f"({a},{b},{c},{d})" for a, b, c, d in bbox_parts(s, w, n, e)]
