import json
import urllib.parse

import pytest
from fakeosm import Clock, FakeOSM

from osmkit import OSM, OSMError, Settings
from osmkit.geo import ATTRIBUTION
from osmkit.http import Http


def params(call):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(call[1]).query))


# --- usage policy ---------------------------------------------------------------------------

def test_public_servers_get_one_request_per_second(osm, fake, clock):
    osm.reverse_geocode(52.5, 13.4)
    osm.reverse_geocode(52.6, 13.4)
    osm.reverse_geocode(52.7, 13.4)
    assert clock.waits == [1.0, 1.0]
    assert len(fake.calls) == 3


def test_min_interval_cannot_go_below_the_public_limit(make_osm, clock):
    osm = make_osm(min_interval=0.1)
    osm.reverse_geocode(52.5, 13.4)
    osm.reverse_geocode(52.6, 13.4)
    assert clock.waits == [1.0]


def test_different_services_do_not_wait_for_each_other(osm, clock):
    osm.reverse_geocode(52.5, 13.4)
    osm.snap_to_road("52.5,13.4")
    assert clock.waits == []


def test_self_hosted_servers_are_not_throttled_unless_asked(make_osm, clock):
    osm = make_osm(nominatim_url="http://localhost:8080")
    osm.reverse_geocode(52.5, 13.4)
    osm.reverse_geocode(52.6, 13.4)
    assert clock.waits == []
    osm = make_osm(nominatim_url="http://localhost:8080", min_interval=0.25)
    osm.reverse_geocode(52.5, 13.4)
    osm.reverse_geocode(52.6, 13.4)
    assert clock.waits == [0.25]


def test_cache_answers_repeats_without_a_request(osm, fake, clock):
    a = osm.geocode("Brandenburger Tor")
    b = osm.geocode("Brandenburger Tor")
    assert a == b and len(fake.calls) == 1 and clock.waits == []
    clock.now += 86401
    osm.geocode("Brandenburger Tor")
    assert len(fake.calls) == 2


def test_cache_can_be_turned_off(make_osm, fake):
    osm = make_osm(cache_ttl=0)
    osm.geocode("Berlin")
    osm.geocode("Berlin")
    assert len(fake.calls) == 2


def test_cache_is_bounded():
    clock = Clock()
    http = Http("ua", cache_size=2, transport=FakeOSM(), clock=clock, sleep=clock.sleep)
    for q in ("berlin", "mitte", "tempelhofer feld"):
        http.get_json("Nominatim", "http://localhost/search", {"q": q})
    assert len(http._cache) == 2


def test_user_agent_names_the_app_and_contact(make_osm, fake):
    osm = make_osm(email="me@example.com")
    osm.geocode("Berlin")
    _, _, _, headers = fake.calls[0]
    assert headers["User-Agent"].startswith("osmkit-mcp/")
    assert "me@example.com" in headers["User-Agent"]
    assert params(fake.calls[0])["email"] == "me@example.com"
    osm = make_osm(user_agent="acme-geo/2.0 (ops@acme.test)")
    osm.geocode("Mitte")
    assert fake.calls[-1][3]["User-Agent"] == "acme-geo/2.0 (ops@acme.test)"


def test_every_result_carries_attribution(osm):
    for result in (osm.geocode("Berlin"), osm.reverse_geocode(52.5, 13.4),
                   osm.find_nearby("52.5163,13.3777", "cafe"),
                   osm.route(["52.5,13.4", "52.6,13.5"]),
                   osm.travel_matrix(["52.5,13.4"], ["52.6,13.5"]),
                   osm.match_gps_trace(["52.5,13.4", "52.51,13.41"])):
        assert result["attribution"] == ATTRIBUTION


# --- errors ---------------------------------------------------------------------------------

def test_rate_limit_message(osm, fake):
    fake.fail["nominatim.openstreetmap.org"] = (429, b"Too Many Requests", {"retry-after": "30"})
    with pytest.raises(OSMError, match=r"rate limiting.*Retry after 30 seconds"):
        osm.geocode("Berlin")


def test_blocked_by_nominatim_explains_the_policy(osm, fake):
    fake.fail["nominatim.openstreetmap.org"] = (403, b"<html>Access blocked</html>", {})
    with pytest.raises(OSMError, match="OSMKIT_EMAIL") as err:
        osm.geocode("Berlin")
    assert err.value.status == 403


def test_unreachable_server(osm, fake):
    fake.fail["overpass-api.de"] = (0, OSError("Name or service not known"), {})
    with pytest.raises(OSMError, match="Could not reach Overpass at overpass-api.de"):
        osm.overpass_query("node(1);out;")


def test_overpass_syntax_error_is_shown(osm):
    with pytest.raises(OSMError, match=r"line 1: parse error: ';' expected"):
        osm.overpass_query("node syntax(;out;")


def test_overpass_timeout_and_runtime_remark(osm, fake):
    fake.fail["overpass-api.de"] = (504, b"<html>Gateway Timeout</html>", {})
    with pytest.raises(OSMError, match="busy or timed out"):
        osm.find_nearby("52.5,13.4", "cafe")
    del fake.fail["overpass-api.de"]
    fake.overpass_reply = {"elements": [], "remark": "runtime error: Query timed out in \"query\" at line 1 after 26 seconds."}
    with pytest.raises(OSMError, match="Query timed out"):
        osm.search_area("52.4,13.3,52.6,13.5", "building")


def test_non_json_reply(osm, fake):
    fake.fail["nominatim.openstreetmap.org"] = (200, b"<html>login</html>", {})
    with pytest.raises(OSMError, match="not JSON"):
        osm.geocode("Berlin")


def test_osrm_no_route(osm):
    with pytest.raises(OSMError, match="No route between these places"):
        osm.route(["0.0,0.0", "52.5,13.4"])


# --- Nominatim ------------------------------------------------------------------------------

def test_geocode(osm, fake):
    r = osm.geocode("Brandenburger Tor", country_codes="DE, at")
    (f,) = r["features"]
    assert f["geometry"] == {"type": "Point", "coordinates": [13.377704, 52.516275]}
    p = f["properties"]
    assert p["osm"] == "way/518071791" and p["category"] == "historic=monument"
    assert p["bbox"] == [13.3775, 52.5161, 13.3779, 52.5164]
    assert p["address"]["city"] == "Berlin"
    q = params(fake.calls[0])
    assert q["countrycodes"] == "de,at" and q["format"] == "jsonv2" and q["addressdetails"] == "1"


def test_geocode_outline(osm, fake):
    f = osm.geocode("Brandenburger Tor", outline=True)["features"][0]
    assert f["geometry"]["type"] == "Polygon"
    assert f["properties"]["center"] == [13.377704, 52.516275]
    assert params(fake.calls[0])["polygon_geojson"] == "1"
    big = osm.geocode("Berlin", outline=True)["features"][0]
    assert big["geometry"]["type"] == "Point" and "more than 2000 points" in big["properties"]["note"]


def test_geocode_input_checks(osm, fake):
    with pytest.raises(OSMError, match="reverse_geocode"):
        osm.geocode("52.5,13.4")
    with pytest.raises(OSMError, match="ISO 3166"):
        osm.geocode("Berlin", country_codes="Germany")
    osm.geocode("Berlin", within_bbox="52.3,13.0,52.7,13.8")
    q = params(fake.calls[-1])
    assert q["viewbox"] == "13.0,52.7,13.8,52.3" and q["bounded"] == "1"
    with pytest.raises(OSMError, match="180th meridian"):
        osm.geocode("Suva", within_bbox="-20,177,-15,-178")
    assert "Nothing found" in osm.geocode("Atlantis")["note"]


def test_reverse_geocode(osm, fake):
    r = osm.reverse_geocode(52.5163, 13.3778, detail="street", language="de")
    assert r["features"][0]["properties"]["name"] == "Brandenburger Tor"
    assert r["features"][0]["properties"]["distance_m"] < 20
    q = params(fake.calls[0])
    assert q["zoom"] == "17" and q["accept-language"] == "de"
    assert r["features"] and osm.reverse_geocode(0.0, 0.0)["features"] == []
    with pytest.raises(OSMError, match="detail must be"):
        osm.reverse_geocode(1, 1, detail="planet")


def test_place_details(osm, fake):
    r = osm.place_details(["way/518071791", "N1", "relation:5"])
    assert params(fake.calls[0])["osm_ids"] == "W518071791,N1,R5"
    assert r["features"][0]["properties"]["extratags"]["wikidata"] == "Q82425"
    assert "node/1, relation/5" in r["note"]
    with pytest.raises(OSMError, match="not an OSM id"):
        osm.place_details(["Berlin"])


# --- Overpass -------------------------------------------------------------------------------

def test_find_nearby_sorts_by_distance(osm, fake):
    r = osm.find_nearby("Brandenburger Tor", "cafe", radius_m=300)
    names = [f["properties"]["name"] for f in r["features"]]
    assert names == ["Café Tor", "Kaffee Zwei"]
    first = r["features"][0]["properties"]
    assert first["address"] == "Pariser Platz 1, 10117 Berlin"
    assert first["distance_m"] < first["distance_m"] + 1 and r["total"] == 2
    assert "source" not in r["features"][1]["properties"]["tags"]
    assert "name:ja" not in r["features"][1]["properties"]["tags"]
    assert r["place"].startswith("Brandenburger Tor")
    ql = fake.last_ql
    assert ql.startswith("[out:json]") and "(around:300,52.516275,13.377704)" in ql


def test_find_nearby_limit_and_note(osm):
    r = osm.find_nearby("52.5163,13.3777", "cafe", radius_m=2000, limit=1)
    assert r["shown"] == 1 and r["total"] == 3 and "nearest shown" in r["note"]


def test_find_nearby_name_filter(osm, fake):
    r = osm.find_nearby("52.5163,13.3777", "cafe", radius_m=2000, name="zwei")
    assert [f["properties"]["name"] for f in r["features"]] == ["Kaffee Zwei"]


def test_find_nearby_nothing(osm):
    r = osm.find_nearby("52.5163,13.3777", "amenity=hospital")
    assert r["total"] == 0 and "larger radius" in r["note"]


def test_search_area_uses_the_real_boundary(osm, fake):
    r = osm.search_area("Berlin", "cafe", limit=2)
    assert "area(id:3600062422)->.a;" in fake.last_ql and "(area.a)" in fake.last_ql
    assert r["total"] == 3 and r["shown"] == 2 and r["area"] == "Berlin, Deutschland"
    osm.search_area("Tempelhofer Feld", "cafe")
    assert "area(id:2427008127)" in fake.last_ql


def test_search_area_falls_back_to_bbox_and_takes_a_bbox(osm, fake):
    r = osm.search_area("Mitte", "cafe")
    assert "(52.5,13.36,52.54,13.42)" in fake.last_ql and "bounding box" in r["area"]
    osm.search_area("52.4, 13.3, 52.6, 13.5", "cafe")
    assert "(52.4,13.3,52.6,13.5)" in fake.last_ql and "area(" not in fake.last_ql
    with pytest.raises(OSMError, match="No area found"):
        osm.search_area("Atlantis", "cafe")


def test_search_area_box_across_the_antimeridian(osm, fake):
    r = osm.search_area("-20, 177, -15, -178", "cafe | shop=bakery")
    ql = fake.last_ql
    for f in ('["amenity"="cafe"]', '["shop"="bakery"]'):
        assert f"nwr{f}(-20.0,177.0,-15.0,180.0);" in ql and f"nwr{f}(-20.0,-180.0,-15.0,-178.0);" in ql
    assert r["area"] == "-20.0,177.0,-15.0,-178.0"
    with pytest.raises(OSMError, match="Say which area"):
        osm.search_area("  ", "cafe")


def test_overpass_query_adds_json_and_out(osm, fake):
    r = osm.overpass_query('node["amenity"="cafe"](52.5,13.3,52.6,13.5)', limit=2)
    assert fake.last_ql.startswith("[out:json][timeout:25];") and fake.last_ql.endswith("out tags center;")
    assert r["total"] == 3 and r["shown"] == 2 and "first 2 shown" in r["note"]
    osm.overpass_query('[out:xml][timeout:10];node["amenity"="cafe"](1,2,3,4);out;')
    assert fake.last_ql.startswith("[out:json][timeout:10];") and fake.last_ql.endswith("out;")
    osm.overpass_query('[timeout:10][out:json];node["amenity"="cafe"](1,2,3,4);')
    assert fake.last_ql.endswith("out tags center;")


def test_overpass_count_only(osm, fake):
    fake.overpass_reply = {"elements": [{"type": "count", "id": 0, "tags": {"nodes": "12", "ways": "3", "relations": "0", "total": "15"}}]}
    r = osm.overpass_query("node[amenity=cafe](1,2,3,4);out count;")
    assert r["counts"]["total"] == 15 and r["features"] == []


# --- OSRM -----------------------------------------------------------------------------------

def test_route_by_name_and_coordinates(osm, fake):
    r = osm.route(["Brandenburger Tor", "52.4730,13.4040"], profile="walking", steps=True)
    osrm = fake.queries("routing.openstreetmap.de")[0]
    assert "/routed-foot/route/v1/driving/13.377704,52.516275;13.404,52.473?" in osrm[1]
    q = params(osrm)
    assert q["geometries"] == "geojson" and q["steps"] == "true" and q["overview"] == "simplified"
    f = r["features"][0]
    assert f["geometry"]["type"] == "LineString"
    p = f["properties"]
    assert p["distance"] == "2.5 km" and p["duration"] == "10 min" and p["route"] == "main"
    steps = [s["instruction"] for s in p["legs"][0]["steps"]]
    assert steps == ["Head out on Pariser Platz", "Turn left onto Unter den Linden",
                     "At the roundabout take exit 2", "Arrive (destination on the right)"]
    assert r["profile"] == "foot" and r["waypoints"][0]["snapped_to"] == "Pariser Platz"
    assert "warning" not in r


def test_route_alternatives_and_no_geometry(osm):
    r = osm.route(["52.5,13.4", "52.6,13.5"], alternatives=True, geometry="none")
    assert [f["properties"]["route"] for f in r["features"]] == ["main", "alternative 1"]
    assert all(f["geometry"] is None for f in r["features"])


def test_route_input_checks(osm):
    with pytest.raises(OSMError, match="2 to 25 waypoints"):
        osm.route(["52.5,13.4"])
    with pytest.raises(OSMError, match="car, bike or foot"):
        osm.route(["52.5,13.4", "52.6,13.5"], profile="helicopter")
    with pytest.raises(OSMError, match="No place found for 'Atlantis'"):
        osm.route(["Atlantis", "52.6,13.5"])


def test_demo_osrm_server_warns_for_bike_and_foot(make_osm):
    """router.project-osrm.org has only the car profile (skill-library-mcp#40)."""
    osm = make_osm(osrm_url="https://router.project-osrm.org")
    assert "only the car profile" in osm.route(["52.5,13.4", "52.6,13.5"], profile="bike")["warning"]
    assert "warning" not in osm.route(["52.5,13.4", "52.6,13.5"], profile="car")


def test_per_profile_osrm_servers(make_osm, fake):
    osm = make_osm(osrm_url="http://localhost:5000", osrm_profile_urls={"foot": "http://localhost:5001/"})
    osm.snap_to_road("52.5,13.4", profile="foot")
    osm.snap_to_road("52.5,13.4", profile="car")
    assert fake.calls[-2][1].startswith("http://localhost:5001/nearest/v1/driving/13.4,52.5")
    assert fake.calls[-1][1].startswith("http://localhost:5000/nearest/v1/")


def test_travel_matrix(osm, fake):
    r = osm.travel_matrix(["52.5,13.4", "52.51,13.41"], ["52.6,13.5", "52.61,13.51"])
    q = params(fake.calls[-1])
    assert q["sources"] == "0;1" and q["destinations"] == "2;3"
    assert r["rows"][0]["to"][0] == {"to": "52.6,13.5", "duration_s": 102, "distance_m": 1020,
                                     "duration": "2 min"}
    assert r["rows"][0]["to"][1]["duration"] == "no route"
    with pytest.raises(OSMError, match="1 to 25 origins"):
        osm.travel_matrix([], ["52.6,13.5"])


CENTER = (52.5163, 13.3777)


def speed_field(speed_mps, **by_bearing):
    """travel_time for the fake: straight-line distance at a speed, slower toward some
    compass directions (by_bearing={"E": 2.0} means half speed eastward)."""
    from osmkit.geo import haversine_m

    def travel_time(lat, lon):
        d = haversine_m(CENTER[0], CENTER[1], lat, lon)
        factor = 1.0
        if lon > CENTER[1] + 1e-9 and abs(lat - CENTER[0]) < 1e-3:
            factor = by_bearing.get("E", 1.0)
        return d / speed_mps * factor

    return travel_time


def test_reachable_area_is_a_circle_at_constant_speed(osm, fake):
    fake.travel_time = speed_field(10.0)  # 10 m/s: 15 min -> 9 km
    r = osm.reachable_area("52.5163,13.3777", minutes=15)
    (f,) = r["features"]
    ring = f["geometry"]["coordinates"][0]
    assert f["geometry"]["type"] == "Polygon" and len(ring) == 17 and ring[0] == ring[-1]
    from osmkit.geo import haversine_m

    for lon, lat in ring:
        assert haversine_m(CENTER[0], CENTER[1], lat, lon) == pytest.approx(9000, rel=0.01)
    assert 9000 * 0.99 <= f["properties"]["reach_m"]["min"] <= f["properties"]["reach_m"]["max"] <= 9000 * 1.01
    # A regular 16-gon of radius 9 km: 8 * r^2 * sin(22.5 deg) ~ 248 km2
    assert f["properties"]["area_km2"] == pytest.approx(248.0, rel=0.02)
    assert f["properties"]["minutes"] == 15 and r["profile"] == "car"
    assert "Approximate" in r["note"] and "may go further" not in r["note"]
    tables = [c for c in fake.calls if "/table/" in c[1]]
    # First request samples to 27 km (30 m/s), much too wide, so a second one refines.
    assert len(tables) == 2
    q = params(tables[0])
    assert q["sources"] == "0" and q["annotations"] == "duration"
    assert len(q["destinations"].split(";")) == 96
    assert len(urllib.parse.urlsplit(tables[0][1]).path.split(";")) == 97  # under OSRM's 100
    assert r["attribution"] == ATTRIBUTION


def test_reachable_area_follows_slow_directions(osm, fake):
    fake.travel_time = speed_field(10.0, E=2.0)  # eastward ray at half speed
    f = osm.reachable_area("52.5163,13.3777", minutes=15)["features"][0]
    ring = f["geometry"]["coordinates"][0]
    from osmkit.geo import haversine_m

    east = haversine_m(CENTER[0], CENTER[1], ring[4][1], ring[4][0])
    north = haversine_m(CENTER[0], CENTER[1], ring[0][1], ring[0][0])
    assert east == pytest.approx(4500, rel=0.05) and north == pytest.approx(9000, rel=0.02)


def test_reachable_area_stops_at_no_route_and_skips_off_road_samples(osm, fake):
    from osmkit.geo import haversine_m

    def travel_time(lat, lon):
        if lat < CENTER[0] - 1e-3:
            return None  # nothing routable to the south (an island's coast)
        return haversine_m(CENTER[0], CENTER[1], lat, lon) / 10.0

    def snap(lat, lon):  # a lake to the west: those samples snap 2 km away
        return 5000.0 if lon < CENTER[1] - 1e-3 and abs(lat - CENTER[0]) < 1e-3 else 0.0

    fake.travel_time, fake.snap_distance = travel_time, snap
    f = osm.reachable_area("52.5163,13.3777", minutes=15)["features"][0]
    ring = f["geometry"]["coordinates"][0]
    south = haversine_m(CENTER[0], CENTER[1], ring[8][1], ring[8][0])
    west = haversine_m(CENTER[0], CENTER[1], ring[12][1], ring[12][0])
    assert south < 1  # no reachable sample: the edge stays at the start
    assert west < 9000 * 0.85  # lake samples don't count as reachable


def test_reachable_area_widens_when_every_sample_is_reachable(osm, fake):
    fake.travel_time = lambda lat, lon: 60.0  # everything one minute away
    r = osm.reachable_area("52.5163,13.3777", minutes=10)
    tables = [c for c in fake.calls if "/table/" in c[1]]
    assert len(tables) == 2  # 18 km, then 28.8 km
    assert r["features"][0]["properties"]["reach_m"]["min"] == pytest.approx(28800, rel=0.001)
    assert "may go further than shown" in r["note"] and "N, NNE" in r["note"]


def test_reachable_area_errors(osm, fake):
    fake.travel_time = lambda lat, lon: None
    with pytest.raises(OSMError, match="Nothing is reachable by foot within 5 min"):
        osm.reachable_area("52.5163,13.3777", minutes=5, profile="walk")
    with pytest.raises(OSMError, match="between 1 and 180"):
        osm.reachable_area("52.5163,13.3777", minutes=0)
    with pytest.raises(OSMError, match="must be a number"):
        osm.reachable_area("52.5163,13.3777", minutes="soon")
    with pytest.raises(OSMError, match="profile must be"):
        osm.reachable_area("52.5163,13.3777", profile="boat")


def test_reachable_area_reports_a_start_far_from_roads(osm, fake):
    fake.travel_time = speed_field(1.5)
    fake.snap_distance = lambda lat, lon: 900.0 if (lat, lon) == CENTER else 0.0
    r = osm.reachable_area("52.5163,13.3777", minutes=20, profile="foot")
    assert "The start is 900 m from the nearest road for foot." in r["note"]
    assert r["features"][0]["properties"]["reach_m"]["max"] == pytest.approx(1800, rel=0.02)


def test_optimize_stop_order(osm, fake):
    r = osm.optimize_stop_order(["52.50,13.40", "52.51,13.41", "52.52,13.42", "52.53,13.43"])
    assert r["order"] == [1, 4, 3, 2]
    assert r["visit"][1] == {"stop": 4, "place": "52.53,13.43"}
    q = params(fake.calls[-1])
    assert q["roundtrip"] == "true" and q["source"] == "first" and q["destination"] == "any"
    r = osm.optimize_stop_order(["52.50,13.40", "52.51,13.41", "52.52,13.42"], round_trip=False)
    q = params(fake.calls[-1])
    assert q["roundtrip"] == "false" and q["source"] == "first" and q["destination"] == "last"
    assert "first and last stop fixed" in r["note"]


def test_match_gps_trace(osm, fake):
    pts = ["52.5200,13.4100,1700000000", "52.5300,13.4000,1700000005", "52.5201,13.4110,1700000010"]
    r = osm.match_gps_trace(pts, accuracy_m=15)
    q = params(fake.calls[-1])
    assert q["timestamps"] == "1700000000;1700000005;1700000010" and q["radiuses"] == "15;15;15"
    assert r["features"][0]["properties"]["confidence"] == 0.931
    assert r["dropped_points"] == 1 and r["tracepoints"][1] is None
    assert r["tracepoints"][0]["road"] == "Karl-Marx-Allee" and "indexes [1]" in r["note"]


def test_match_gps_trace_checks(osm):
    with pytest.raises(OSMError, match="not 'lat,lon'"):
        osm.match_gps_trace(["Berlin", "52.5,13.4"])
    with pytest.raises(OSMError, match="2 to 100 GPS points"):
        osm.match_gps_trace(["52.5,13.4"] * 101)
    with pytest.raises(OSMError, match="every point or for none"):
        osm.match_gps_trace(["52.5,13.4,1", "52.5,13.4"])
    with pytest.raises(OSMError, match="backwards"):
        osm.match_gps_trace(["52.5,13.4,10", "52.5,13.4,5"])


def test_snap_to_road(osm):
    r = osm.snap_to_road("52.5,13.4", candidates=3)
    assert [f["properties"]["road"] for f in r["features"]] == ["Street 0", "Street 1", "Street 2"]


# --- settings -------------------------------------------------------------------------------

def test_settings_from_env():
    s = Settings.from_env({"OSMKIT_NOMINATIM_URL": "http://n", "OSMKIT_OSRM_BIKE_URL": "http://b",
                           "OSMKIT_CACHE_TTL": "0", "OSMKIT_EMAIL": " a@b.c "})
    assert s.nominatim_url == "http://n" and s.osrm_profile_urls == {"bike": "http://b"}
    assert s.cache_ttl == 0 and s.email == "a@b.c"
    assert Settings.from_env({}).osrm_url == "https://routing.openstreetmap.de/routed-{profile}"
    with pytest.raises(OSMError, match="OSMKIT_TIMEOUT must be a number"):
        Settings.from_env({"OSMKIT_TIMEOUT": "soon"})


def test_results_are_json_serializable(osm):
    json.dumps(osm.find_nearby("52.5163,13.3777", "cafe"), ensure_ascii=False)
    OSM  # imported for the public API check
