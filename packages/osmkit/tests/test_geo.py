import pytest

from osmkit import OSMError
from osmkit.geo import (duration_text, element_feature, haversine_m, km_text, name_filter,
                        parse_bbox, parse_latlon, tag_filters)


@pytest.mark.parametrize("text, expected", [
    ("52.52,13.40", (52.52, 13.40, None)),
    (" 52.52 , 13.40 ", (52.52, 13.40, None)),
    ("52.52 13.40", (52.52, 13.40, None)),
    ("(-33.86, 151.21)", (-33.86, 151.21, None)),
    ("52.52,13.40,1700000000", (52.52, 13.40, 1700000000.0)),
    ("Berlin", None),
    ("10 Downing Street", None),
    ("52.52,13.40 Berlin", None),
])
def test_parse_latlon(text, expected):
    assert parse_latlon(text) == expected


def test_swapped_coordinates_get_a_hint():
    with pytest.raises(OSMError, match="latitude first"):
        parse_latlon("151.21,-33.86")
    with pytest.raises(OSMError, match="Longitude 200"):
        parse_latlon("10,200")


def test_bbox_order_is_checked():
    assert parse_bbox("52.4,13.3,52.6,13.5") == (52.4, 13.3, 52.6, 13.5)
    assert parse_bbox("[52.4, 13.3, 52.6, 13.5]") == (52.4, 13.3, 52.6, 13.5)
    assert parse_bbox("Berlin") is None
    with pytest.raises(OSMError, match="south,west,north,east"):
        parse_bbox("52.6,13.3,52.4,13.5")


def test_haversine():
    # Berlin to Paris is about 878 km.
    assert 870_000 < haversine_m(52.52, 13.405, 48.8566, 2.3522) < 885_000
    assert haversine_m(1, 1, 1, 1) == 0


def test_human_texts():
    assert km_text(950) == "950 m" and km_text(12345) == "12.3 km"
    assert duration_text(30) == "30 s" and duration_text(600) == "10 min"
    assert duration_text(3900) == "1 h 5 min"


@pytest.mark.parametrize("what, expected", [
    ("cafe", ['["amenity"="cafe"]']),
    ("Cafes", ['["amenity"="cafe"]']),
    ("ev charging", ['["amenity"="charging_station"]']),
    ("Bus stop", ['["highway"="bus_stop"]']),
    ("amenity=cafe", ['["amenity"="cafe"]']),
    ("shop", ['["shop"]']),
    ("wheelchair=*", ['["wheelchair"]']),
    ("cuisine~pizza", ['["cuisine"~"pizza",i]']),
    ("amenity!=parking", ['["amenity"!="parking"]']),
    ("cafe, diet:vegan=yes", ['["amenity"="cafe"]["diet:vegan"="yes"]']),
    ("cafe, wifi", ['["amenity"="wifi"]["amenity"="cafe"]', '["shop"="wifi"]["amenity"="cafe"]',
                    '["tourism"="wifi"]["amenity"="cafe"]', '["leisure"="wifi"]["amenity"="cafe"]',
                    '["healthcare"="wifi"]["amenity"="cafe"]', '["office"="wifi"]["amenity"="cafe"]',
                    '["craft"="wifi"]["amenity"="cafe"]']),
    # Alternatives of one key become one regex (the open-streetmap-mcp#5 bug).
    ("cafe | restaurant | fast food", ['["amenity"~"^(cafe|restaurant|fast_food)$"]']),
    ("cafe or bakery", ['["amenity"="cafe"]', '["shop"="bakery"]']),
])
def test_tag_filters(what, expected):
    assert tag_filters(what) == expected


def test_unknown_word_tries_common_keys():
    assert '["shop"="wine"]' in tag_filters("wine")


def test_filters_escape_quotes():
    assert tag_filters('name="Joe\'s" "bar"') == ['["name"="Joe\'s\\" \\"bar"]']
    with pytest.raises(OSMError):
        tag_filters("")
    with pytest.raises(OSMError, match="no value"):
        tag_filters("amenity=")


def test_name_filter_escapes_regex():
    assert name_filter("Café (Mitte)") == '["name"~"Café \\\\(Mitte\\\\)",i]'
    assert name_filter("") == ""


def test_element_feature_shapes():
    way = {"type": "way", "id": 5, "tags": {"building": "yes", "name": "Hall"},
           "geometry": [{"lat": 1, "lon": 1}, {"lat": 1, "lon": 2}, {"lat": 2, "lon": 2}, {"lat": 1, "lon": 1}]}
    f = element_feature(way)
    assert f["geometry"]["type"] == "Polygon"
    assert f["properties"]["osm"] == "way/5" and f["properties"]["category"] == "building=yes"
    road = {"type": "way", "id": 6, "tags": {"highway": "primary"},
            "geometry": [{"lat": 1, "lon": 1}, {"lat": 1, "lon": 2}]}
    assert element_feature(road)["geometry"]["type"] == "LineString"
    rel = {"type": "relation", "id": 7, "tags": {"type": "route"}}
    assert element_feature(rel)["geometry"] is None


def test_language_picks_the_local_name():
    el = {"type": "node", "id": 1, "lat": 0, "lon": 0,
          "tags": {"name": "München", "name:en": "Munich", "name:fr": "Munich", "source": "x"}}
    f = element_feature(el, "en")
    assert f["properties"]["name"] == "Munich"
    assert f["properties"]["tags"] == {"name": "München", "name:en": "Munich"}
