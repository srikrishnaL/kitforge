"""Coordinates, distances, GeoJSON and Overpass filters: the pure parts, no network."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .errors import OSMError

ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)"

_NUM = r"[-+]?\d+(?:\.\d+)?"
_COORD_RE = re.compile(rf"^\s*\(?\s*({_NUM})\s*[,;\s]\s*({_NUM})\s*(?:[,;\s]\s*({_NUM}))?\s*\)?\s*$")


def rnd(x: float, digits: int = 6) -> float:
    return round(float(x), digits)


def check_latlon(lat: float, lon: float, what: str = "coordinate") -> Tuple[float, float]:
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise OSMError(f"The {what} is not a number.")
    if abs(lat) > 90:
        hint = " It looks like longitude,latitude: give latitude first." if abs(lon) <= 90 else ""
        raise OSMError(f"Latitude {lat} is outside -90..90 in the {what}.{hint}")
    if abs(lon) > 180:
        raise OSMError(f"Longitude {lon} is outside -180..180 in the {what}.")
    return lat, lon


def parse_latlon(text: str) -> Optional[Tuple[float, float, Optional[float]]]:
    """``"52.52, 13.40"`` (latitude first) to ``(52.52, 13.40, None)``; a third number is kept
    (a timestamp in GPS traces). Returns ``None`` when ``text`` is not coordinates."""
    m = _COORD_RE.match(str(text))
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    check_latlon(lat, lon, f"coordinate {text.strip()!r}")
    third = float(m.group(3)) if m.group(3) is not None else None
    return lat, lon, third


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters."""
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def destination(lat: float, lon: float, bearing_deg: float, dist_m: float) -> Tuple[float, float]:
    """The point ``dist_m`` meters from ``(lat, lon)`` in direction ``bearing_deg`` (0 = north),
    on a sphere. Longitude is wrapped to -180..180."""
    r = 6371008.8
    p1, l1, b = math.radians(lat), math.radians(lon), math.radians(bearing_deg)
    d = dist_m / r
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    lon2 = (math.degrees(l2) + 540) % 360 - 180
    return math.degrees(p2), lon2


def ring_area_m2(ring: Sequence[Sequence[float]]) -> float:
    """Area of a small ``[lon, lat]`` ring in square meters (local equirectangular projection
    around its first point, good to a fraction of a percent over a few hundred km)."""
    if len(ring) < 4:
        return 0.0
    r = 6371008.8
    lat0 = math.radians(ring[0][1])
    lon0 = ring[0][0]
    xy = [(math.radians(((lon - lon0 + 540) % 360) - 180) * r * math.cos(lat0), math.radians(lat) * r)
          for lon, lat in ring]
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:]))) / 2


def parse_bbox(text: str, wrap: bool = False) -> Optional[Tuple[float, float, float, float]]:
    """``"south,west,north,east"`` to a tuple, or ``None`` when ``text`` is not four numbers.

    With ``wrap=True`` a west greater than east is a box across the 180th meridian
    (``-20,177,-15,-178`` for Fiji); otherwise it is an error.
    """
    parts = re.split(r"\s*[,;\s]\s*", str(text).strip().strip("[]()"))
    if len(parts) != 4:
        return None
    try:
        s, w, n, e = (float(p) for p in parts)
    except ValueError:
        return None
    check_latlon(s, w, "bounding box")
    check_latlon(n, e, "bounding box")
    if s >= n:
        raise OSMError(f"Bounding box south ({s}) must be less than north ({n}); "
                       "the order is south,west,north,east.")
    if w == e:
        raise OSMError(f"Bounding box west and east are both {w}; "
                       "the order is south,west,north,east.")
    if w > e and not wrap:
        raise OSMError(f"Bounding box west ({w}) must be less than east ({e}); "
                       "the order is south,west,north,east.")
    return s, w, n, e


def bbox_parts(s: float, w: float, n: float, e: float) -> List[Tuple[float, float, float, float]]:
    """Split a box whose west is east of its east (it crosses the 180th meridian) into two."""
    if w <= e:
        return [(s, w, n, e)]
    return [(s, w, n, 180.0), (s, -180.0, n, e)]


def km_text(meters: float) -> str:
    return f"{meters / 1000:.1f} km" if meters >= 1000 else f"{round(meters)} m"


def duration_text(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return f"{int(round(seconds))} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def feature(geometry: Optional[Dict[str, Any]], properties: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "Feature", "geometry": geometry,
            "properties": {k: v for k, v in properties.items() if v not in (None, "", [], {})}}


def point(lat: float, lon: float) -> Dict[str, Any]:
    return {"type": "Point", "coordinates": [rnd(lon), rnd(lat)]}


def collection(features: List[Dict[str, Any]], **members: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"type": "FeatureCollection"}
    out.update({k: v for k, v in members.items() if v not in (None, "", [], {})})
    out["features"] = features
    out["attribution"] = ATTRIBUTION
    return out


def round_geometry(geom: Any, digits: int = 6) -> Any:
    if isinstance(geom, dict):
        return {k: (round_geometry(v, digits) if k in ("coordinates", "geometries") else v)
                for k, v in geom.items()}
    if isinstance(geom, list):
        return [round_geometry(g, digits) for g in geom]
    if isinstance(geom, float):
        return round(geom, digits)
    return geom


def count_positions(geom: Any) -> int:
    if isinstance(geom, dict):
        if "coordinates" in geom:
            return count_positions(geom["coordinates"])
        return sum(count_positions(g) for g in geom.get("geometries", []))
    if isinstance(geom, list):
        if geom and all(isinstance(x, (int, float)) for x in geom):
            return 1
        return sum(count_positions(g) for g in geom)
    return 0


# --- Overpass filters ----------------------------------------------------------------------

#: Plain words people use, mapped to OSM tags. Anything else is tried as a value of the
#: common keys (amenity, shop, tourism, leisure...), and "key=value" always works.
SHORTCUTS: Dict[str, str] = {
    "cafe": "amenity=cafe", "coffee": "amenity=cafe", "restaurant": "amenity=restaurant",
    "bar": "amenity=bar", "pub": "amenity=pub", "fast_food": "amenity=fast_food",
    "pharmacy": "amenity=pharmacy", "chemist": "amenity=pharmacy", "hospital": "amenity=hospital",
    "clinic": "amenity=clinic", "doctor": "amenity=doctors", "doctors": "amenity=doctors",
    "dentist": "amenity=dentist", "school": "amenity=school", "university": "amenity=university",
    "library": "amenity=library", "bank": "amenity=bank", "atm": "amenity=atm",
    "fuel": "amenity=fuel", "gas_station": "amenity=fuel", "petrol_station": "amenity=fuel",
    "charging_station": "amenity=charging_station", "ev_charging": "amenity=charging_station",
    "ev_charger": "amenity=charging_station", "parking": "amenity=parking",
    "bicycle_parking": "amenity=bicycle_parking", "toilet": "amenity=toilets",
    "toilets": "amenity=toilets", "police": "amenity=police", "post_office": "amenity=post_office",
    "drinking_water": "amenity=drinking_water", "water": "amenity=drinking_water",
    "bench": "amenity=bench", "place_of_worship": "amenity=place_of_worship",
    "cinema": "amenity=cinema", "theatre": "amenity=theatre", "kindergarten": "amenity=kindergarten",
    "fire_station": "amenity=fire_station", "marketplace": "amenity=marketplace",
    "bicycle_rental": "amenity=bicycle_rental", "car_rental": "amenity=car_rental",
    "supermarket": "shop=supermarket", "grocery": "shop=supermarket", "bakery": "shop=bakery",
    "convenience": "shop=convenience", "convenience_store": "shop=convenience",
    "hotel": "tourism=hotel", "hostel": "tourism=hostel", "camp_site": "tourism=camp_site",
    "museum": "tourism=museum", "viewpoint": "tourism=viewpoint", "attraction": "tourism=attraction",
    "park": "leisure=park", "playground": "leisure=playground", "gym": "leisure=fitness_centre",
    "fitness_centre": "leisure=fitness_centre", "swimming_pool": "leisure=swimming_pool",
    "bus_stop": "highway=bus_stop", "train_station": "railway=station", "station": "railway=station",
    "tram_stop": "railway=tram_stop", "subway_station": "station=subway",
    "airport": "aeroway=aerodrome", "peak": "natural=peak", "defibrillator": "emergency=defibrillator",
    "aed": "emergency=defibrillator",
}
_FALLBACK_KEYS = ("amenity", "shop", "tourism", "leisure", "healthcare", "office", "craft")
_KEY_RE = re.compile(r'^\s*([A-Za-z0-9_:.\-]+|"[^"]+")\s*(!=|=|!~|~)?\s*(.*?)\s*$')
_FILTER_KEYS = ("amenity", "shop", "tourism", "leisure", "healthcare", "office", "craft",
                "historic", "natural", "railway", "highway", "aeroway", "emergency", "public_transport",
                "building", "man_made", "sport", "station", "place", "landuse", "waterway")


def ql_string(value: str) -> str:
    """An Overpass QL string literal."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _one_filter(text: str) -> str:
    m = _KEY_RE.match(text)
    if not m or not m.group(1):
        raise OSMError(f"Can't read the tag filter {text!r}. Use key=value (amenity=cafe), key "
                       "(any value), key~regex or key!=value.")
    key, op, value = m.group(1).strip('"'), m.group(2), m.group(3)
    if not op or (op == "=" and value.strip() == "*"):
        return f"[{ql_string(key)}]"
    if op in ("=", "!=") and value == "":
        raise OSMError(f"The tag filter {text!r} has no value after {op}.")
    flag = ",i" if op in ("~", "!~") else ""
    return f"[{ql_string(key)}{op}{ql_string(value.strip(chr(34)))}{flag}]"


def tag_filters(what: str) -> List[str]:
    """Overpass filter groups for ``what``; each group is one or more ``[...]`` that all must
    match, and the groups are alternatives (union).

    ``what`` is a plain word (``cafe``, ``ev charging``), a tag (``amenity=cafe``,
    ``shop``, ``cuisine~pizza``), several tags joined by ``,`` or `` and `` that must all match,
    or alternatives joined by ``|`` or `` or ``. Alternatives that are plain values of one key
    become one regex filter (``["amenity"~"^(cafe|restaurant)$"]``).
    """
    text = str(what or "").strip()
    if not text:
        raise OSMError("Say what to look for, e.g. cafe, amenity=pharmacy or shop=bakery.")
    alternatives = [a.strip() for a in re.split(r"\s*\|\s*|\s+or\s+", text) if a.strip()]
    groups: List[List[str]] = []
    for alt in alternatives:
        parts = [p.strip() for p in re.split(r"\s*,\s*|\s+and\s+", alt) if p.strip()]
        group: List[str] = []
        for part in parts:
            word = re.sub(r"[\s\-]+", "_", part.lower())
            if not re.search(r"[=~!]", part):
                if word in SHORTCUTS:
                    part = SHORTCUTS[word]
                elif word.endswith("s") and word[:-1] in SHORTCUTS:
                    part = SHORTCUTS[word[:-1]]
                elif ":" not in word and word not in _FILTER_KEYS and "_" not in word[:1]:
                    group.append("FALLBACK:" + word)
                    continue
            group.append(_one_filter(part))
        groups.append(group)
    # Merge "amenity=cafe | amenity=restaurant" into one regex filter.
    singles = [g[0] for g in groups if len(g) == 1]
    if len(groups) > 1 and len(singles) == len(groups):
        parsed = [re.match(r'^\["([^"\\]+)"="([^"\\]+)"\]$', s) for s in singles]
        if all(parsed) and len({p.group(1) for p in parsed}) == 1:  # type: ignore[union-attr]
            key = parsed[0].group(1)  # type: ignore[union-attr]
            values = "|".join(regex_escape(p.group(2)) for p in parsed)  # type: ignore[union-attr]
            groups = [[f"[{ql_string(key)}~{ql_string('^(' + values + ')$')}]"]]
    out: List[str] = []
    for group in groups:
        fallbacks = [g for g in group if g.startswith("FALLBACK:")]
        rest = "".join(g for g in group if not g.startswith("FALLBACK:"))
        if not fallbacks:
            out.append(rest)
            continue
        if len(fallbacks) > 1:
            raise OSMError(f"Can't tell which tags {what!r} means. Use key=value, e.g. "
                           "amenity=cafe.")
        word = fallbacks[0][len("FALLBACK:"):]
        out.extend(f"[{ql_string(k)}={ql_string(word)}]{rest}" for k in _FALLBACK_KEYS)
    return out


def regex_escape(text: str) -> str:
    """Escape the POSIX regex characters Overpass understands (and nothing else)."""
    return re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", text)


def name_filter(name: str) -> str:
    name = str(name or "").strip()
    return f'["name"~{ql_string(regex_escape(name))},i]' if name else ""


# --- Overpass elements to GeoJSON ----------------------------------------------------------

_DROP_TAG = re.compile(r"^(source|note|fixme|FIXME|created_by|check_date|survey|"
                       r"(old_|alt_|short_|official_)?name:[a-zA-Z]{2,3}([-_][A-Za-z0-9]+)*|"
                       r"wikipedia:.*|tiger:.*|gnis:.*|import_uuid)(:.*)?$")
_AREA_KEYS = {"building", "landuse", "leisure", "amenity", "natural", "area", "place", "boundary",
              "shop", "tourism", "parking", "historic", "man_made", "water"}


def osm_ref(osm_type: str, osm_id: Any) -> str:
    t = {"N": "node", "W": "way", "R": "relation"}.get(str(osm_type)[:1].upper(), str(osm_type))
    return f"{t}/{osm_id}"


def category(tags: Dict[str, str]) -> str:
    for key in _FILTER_KEYS:
        if key in tags and key not in ("building", "name"):
            return f"{key}={tags[key]}"
    return f"building={tags['building']}" if "building" in tags else ""


def address(tags: Dict[str, str]) -> str:
    street = " ".join(x for x in (tags.get("addr:street") or tags.get("addr:place"),
                                  tags.get("addr:housenumber")) if x)
    city = " ".join(x for x in (tags.get("addr:postcode"), tags.get("addr:city")) if x)
    return ", ".join(x for x in (street, city) if x)


def name_keys(language: str) -> List[str]:
    """OSM ``name:*`` suffixes to try for a language, best first.

    ``language`` is a BCP 47 tag or an Accept-Language list: ``zh-Hant-TW`` tries ``zh-Hant-TW``,
    ``zh-Hant``, ``zh-TW``, ``zh``; ``"sr-Latn, en;q=0.8"`` tries ``sr-Latn``, ``sr``, then ``en``.
    """
    ranges = []
    for i, part in enumerate(str(language or "").split(",")):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        m = re.search(r"q\s*=\s*([0-9.]+)", params)
        if m:
            try:
                q = float(m.group(1))
            except ValueError:
                q = 0.0
        tag = tag.strip().replace("_", "-")
        if tag and tag != "*" and q > 0:
            ranges.append((-q, i, tag))
    keys: List[str] = []
    for _, _, tag in sorted(ranges):
        subs = [x for x in tag.split("-") if x]
        if not subs or not re.fullmatch(r"[A-Za-z]{2,8}", subs[0]):
            continue
        lang = subs[0].lower()
        script = next((x.title() for x in subs[1:3] if re.fullmatch(r"[A-Za-z]{4}", x)), "")
        region = next((x.upper() for x in subs[1:3] if re.fullmatch(r"[A-Za-z]{2}|[0-9]{3}", x)), "")
        for key in ("-".join(x for x in (lang, script, region) if x),
                    f"{lang}-{script}" if script else "", f"{lang}-{region}" if region else "", lang):
            if key and key not in keys:
                keys.append(key)
    return keys


def local_name(tags: Dict[str, str], language: str) -> Optional[Tuple[str, str]]:
    """The ``(key, value)`` of the best ``name:<lang>`` tag for ``language``, if the element has one."""
    if not language:
        return None
    by_lower = {k.lower(): k for k in tags if k.startswith("name:")}
    for suffix in name_keys(language):
        key = by_lower.get(f"name:{suffix}".lower())
        if key and tags[key]:
            return key, tags[key]
    return None


def tidy_tags(tags: Dict[str, str], language: str = "") -> Dict[str, str]:
    keep = {}
    local = local_name(tags, language)
    for k, v in tags.items():
        if local and k == local[0]:
            keep[k] = v
        elif not _DROP_TAG.match(k) and not k.startswith("addr:"):
            keep[k] = v
    return keep


def element_geometry(el: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if "lat" in el and "lon" in el:
        return point(el["lat"], el["lon"])
    geom = el.get("geometry")
    if isinstance(geom, list) and geom and all(isinstance(g, dict) and "lat" in g for g in geom):
        coords = [[rnd(g["lon"]), rnd(g["lat"])] for g in geom]
        tags = el.get("tags") or {}
        closed = len(coords) >= 4 and coords[0] == coords[-1]
        if closed and (tags.keys() & _AREA_KEYS) and tags.get("area") != "no":
            return {"type": "Polygon", "coordinates": [coords]}
        return {"type": "LineString", "coordinates": coords}
    center = el.get("center")
    if isinstance(center, dict) and "lat" in center:
        return point(center["lat"], center["lon"])
    return None


def element_location(el: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    if "lat" in el and "lon" in el:
        return el["lat"], el["lon"]
    c = el.get("center")
    if isinstance(c, dict) and "lat" in c:
        return c["lat"], c["lon"]
    b = el.get("bounds")
    if isinstance(b, dict) and "minlat" in b:
        return (b["minlat"] + b["maxlat"]) / 2, (b["minlon"] + b["maxlon"]) / 2
    return None


def element_feature(el: Dict[str, Any], language: str = "",
                    origin: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    tags = el.get("tags") or {}
    props: Dict[str, Any] = {
        "osm": osm_ref(el.get("type", ""), el.get("id")),
        "name": (local_name(tags, language) or ("", None))[1] or tags.get("name"),
    }
    props["category"] = category(tags)
    if origin is not None:
        loc = element_location(el)
        if loc is not None:
            props["distance_m"] = round(haversine_m(origin[0], origin[1], loc[0], loc[1]))
    props["address"] = address(tags)
    props["tags"] = tidy_tags(tags, language)
    return feature(element_geometry(el), props)


def overpass_counts(elements: Iterable[Dict[str, Any]]) -> Optional[Dict[str, int]]:
    for el in elements:
        if el.get("type") == "count":
            tags = el.get("tags") or {}
            try:
                return {k: int(v) for k, v in tags.items()}
            except (TypeError, ValueError):
                return None
    return None


def bbox_from_nominatim(bb: Sequence[Any]) -> Optional[List[float]]:
    """Nominatim's ``[south, north, west, east]`` strings to GeoJSON ``[west, south, east, north]``."""
    try:
        s, n, w, e = (float(x) for x in bb)
    except (TypeError, ValueError):
        return None
    return [rnd(w), rnd(s), rnd(e), rnd(n)]
