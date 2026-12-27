"""Maps integration with fake TomTom responses (documented format). Run: python -m pytest -q test_maps.py"""
import json, os, time, pytest
import core, maps

GEO = {"results": [{"position": {"lat": 12.97, "lon": 77.59}}]}
ROUTE = {"routes": [{"summary": {"lengthInMeters": 7321, "travelTimeInSeconds": 1500, "trafficDelayInSeconds": 0, "noTrafficTravelTimeInSeconds": 1260}}]}
calls = []

def fake(url, params):
    calls.append(url)
    return GEO if "geocode" in url else ROUTE

@pytest.fixture(autouse=True)
def setup():
    core.DB = "test_maps.db"
    if os.path.exists("test_maps.db"): os.remove("test_maps.db")
    core.init(); core.SIM_SPEED = 10
    maps._cache.clear(); maps._calls.update(day="", n=0); maps._fails.update(n=0, until=0.0)
    maps.KEY, maps.DAILY_LIMIT, maps.fetch = "test", 2300, fake
    calls.clear()
    r = dict(id="r", name="R", city="X", cuisine="c", rating=4, lat=12.95, lon=77.60, city_lat=12.95, city_lon=77.60, open=True, hours="")
    d = dict(id="d", rid="r", name="D", price=100, veg=True, egg=False, jain=False, allergens=[], spice=1, prep=10)
    with core.db() as c:
        c.execute("INSERT INTO restaurants VALUES('r',?)", (json.dumps(r),)); c.execute("INSERT INTO dishes VALUES('d','r',?)", (json.dumps(d),))
    yield
    maps.KEY = ""

R = dict(lat=12.95, lon=77.60, city_lat=12.95, city_lon=77.60)

def test_geocode_and_route_parse_and_cache():
    assert maps.geocode("MG Road", "Bengaluru") == (12.97, 77.59) and maps.geocode("mg road", "bengaluru") == (12.97, 77.59)
    assert len(calls) == 1                                           # second lookup came from the cache
    assert maps.route(12.95, 77.60, 12.97, 77.59) == {"minutes": 25, "km": 7.3, "delay_min": 4}

def test_delay_is_live_time_minus_free_flow():
    assert maps.route(1, 1, 2, 2)["delay_min"] == 4                      # 1500 s live - 1260 s free-flow, even though trafficDelayInSeconds says 0
    ROUTE["routes"][0]["summary"].pop("noTrafficTravelTimeInSeconds"); ROUTE["routes"][0]["summary"]["trafficDelayInSeconds"] = 180
    maps._cache.clear(); assert maps.route(1, 1, 2, 2)["delay_min"] == 3  # older responses: fall back to trafficDelayInSeconds
    ROUTE["routes"][0]["summary"]["noTrafficTravelTimeInSeconds"] = 1260; ROUTE["routes"][0]["summary"]["trafficDelayInSeconds"] = 0

def test_failure_fails_safe_and_pauses():
    def boom(url, params): raise TimeoutError()
    maps.fetch = boom
    assert maps.route(1, 1, 2, 2) is None and maps.route(1, 1, 3, 3) is None and maps.route(1, 1, 4, 4) is None
    assert not maps.enabled()                                        # three misses in a row pause calls for a minute

def test_daily_quota_guard():
    maps.DAILY_LIMIT = 1
    assert maps.route(1, 1, 2, 2) and maps.route(5, 5, 6, 6) is None and calls.__len__() == 1

def test_eta_uses_live_route_else_formula():
    live = {"lat": 12.97, "lon": 77.59, "city": "X"}
    assert core.eta_live(live, R, 10)[:2] == (35, "live_traffic")      # prep 10 + route 25
    assert core.eta_live({"city": "X"}, R, 10)[1] == "estimate"        # no coordinates: never guess a route
    maps.fetch = lambda u, p: (_ for _ in ()).throw(TimeoutError())
    maps._cache.clear()
    m, src, _ = core.eta_live(live, R, 10)
    assert src == "estimate" and m >= 10                               # outage: falls back to the formula

def test_address_is_geocoded_on_signup_and_update():
    t, p = core.signup("m@x.com", "longenough", {"diet": "veg", "allergens": [], "city": "X", "address": "MG Road"})
    assert (p["lat"], p["lon"]) == (12.97, 77.59)
    uid, _ = core.auth(t)
    GEO["results"][0]["position"] = {"lat": 13.0, "lon": 77.5}
    assert core.update_profile(uid, {"diet": "veg", "allergens": [], "city": "X", "address": "Whitefield"})["lat"] == 13.0   # new address, new coordinates
    assert core.update_profile(uid, {"diet": "veg", "allergens": [], "city": "X", "address": "Whitefield"})["lon"] == 77.5   # same address keeps them
    GEO["results"][0]["position"] = {"lat": 12.97, "lon": 77.59}
    maps.KEY = ""
    _, p2 = core.signup("n@x.com", "longenough", {"diet": "veg", "allergens": [], "city": "X", "address": "MG Road"})
    assert "lat" not in p2                                             # no key: address kept, no coordinates

def test_preview_and_order_keep_the_shown_live_eta():
    uid, p = core.auth(core.new_user({"diet": "veg", "allergens": [], "city": "X", "lat": 12.97, "lon": 77.59}))
    core.set_item(uid, p, "d", 1)
    pv = core.preview(uid, p)
    assert (pv["eta_min"], pv["eta_source"], pv["traffic_delay_min"]) == (35, "live_traffic", 4)
    maps.fetch = lambda u, p: (_ for _ in ()).throw(TimeoutError()); maps._cache.clear()   # maps die between preview and order
    o = core.place(uid, p, pv["confirmation_id"])
    assert o["eta_min"] == 35 and o["eta_source"] == "live_traffic"    # the order keeps the ETA the user confirmed
