"""Real distance and traffic through TomTom (free tier about 2,500 requests/day). Every call fails safe:
on any problem it returns None and core falls back to the distance formula, so ordering never depends on this service."""
import json, math, os, ssl, time, urllib.parse, urllib.request
try:  # use the same certificate list as the AI client: some Windows Pythons cannot verify TomTom with the system one
    import certifi; _CTX = ssl.create_default_context(cafile=certifi.where())
except Exception: _CTX = None

KEY = os.getenv("TOMTOM_KEY", "").strip()
MODE = os.getenv("TOMTOM_MODE", "car")
DAILY_LIMIT = 2300                      # stay under the free quota
_cache, _calls, _fails = {}, {"day": "", "n": 0}, {"n": 0, "until": 0.0}

def enabled():
    today = time.strftime("%Y-%m-%d")
    if _calls["day"] != today: _calls.update(day=today, n=0)
    return bool(KEY) and time.time() >= _fails["until"] and _calls["n"] < DAILY_LIMIT

def fetch(url, params):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode({**params, "key": KEY}), headers={"User-Agent": "twiggy-genie"})
    with urllib.request.urlopen(req, timeout=3, context=_CTX) as r: return json.loads(r.read())

def _call(url, params, ttl, cache_key):
    hit = _cache.get(cache_key)
    if hit and hit[0] > time.time(): return hit[1]
    if not enabled(): return None
    _calls["n"] += 1
    try:
        out = fetch(url, params); _fails["n"] = 0
    except Exception as e:
        print(f"[maps] {type(e).__name__}: {e}", flush=True)   # visible in the server window
        _fails["n"] += 1
        if _fails["n"] >= 3: _fails.update(n=0, until=time.time() + 60)   # pause for a minute after 3 failures in a row
        return None
    if len(_cache) > 2000: _cache.clear()
    _cache[cache_key] = (time.time() + ttl, out)
    return out

def geocode(address, city=""):
    """Street address -> (lat, lon), or None."""
    q = f"{address}, {city}".strip(", ")
    data = _call("https://api.tomtom.com/search/2/geocode/" + urllib.parse.quote(q, safe="") + ".json",
                 {"limit": 1, "countrySet": "IN"}, 30 * 86400, ("g", q.lower()))
    try:
        pos = data["results"][0]["position"]; return float(pos["lat"]), float(pos["lon"])
    except (TypeError, KeyError, IndexError, ValueError): return None

def route(lat1, lon1, lat2, lon2):
    """Fastest road route with live traffic -> {'minutes', 'km', 'delay_min'}, or None."""
    data = _call(f"https://api.tomtom.com/routing/1/calculateRoute/{lat1:.5f},{lon1:.5f}:{lat2:.5f},{lon2:.5f}/json",
                 {"routeType": "fastest", "traffic": "true", "travelMode": MODE, "routeRepresentation": "summaryOnly", "computeTravelTimeFor": "all"},
                 300, ("r", f"{lat1:.3f},{lon1:.3f}:{lat2:.3f},{lon2:.3f}"))   # cached 5 minutes per ~100 m cell
    try:
        s = data["routes"][0]["summary"]
        delay = s["travelTimeInSeconds"] - s["noTrafficTravelTimeInSeconds"] if "noTrafficTravelTimeInSeconds" in s else s.get("trafficDelayInSeconds", 0)
        return {"minutes": max(1, math.ceil(s["travelTimeInSeconds"] / 60)), "km": round(s["lengthInMeters"] / 1000, 1),
                "delay_min": round(max(0, delay) / 60)}   # TomTom's own trafficDelay can read 0 while live time is well above free-flow
    except (TypeError, KeyError, IndexError): return None
