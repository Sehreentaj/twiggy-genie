"""Checks your TomTom key end to end. Run in the terminal where TOMTOM_KEY is set:  python check_maps.py"""
import json, os, ssl, urllib.error, urllib.parse, urllib.request
import certifi
CTX = ssl.create_default_context(cafile=certifi.where())
raw = os.getenv("TOMTOM_KEY", "")
key = raw.strip()
if raw != key: print("Note: your key had a space or line break at the end. Set it again on ONE line.\n")
if not key: raise SystemExit("TOMTOM_KEY is not set in this terminal. Run: $env:TOMTOM_KEY=\"your-key\"")

def get(url):
    try:
        with urllib.request.urlopen(url + "&key=" + key, timeout=8, context=CTX) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:200]
    except Exception as e: return None, repr(e)

s, d = get("https://api.tomtom.com/search/2/geocode/" + urllib.parse.quote("MG Road, Bengaluru", safe="") + ".json?limit=1&countrySet=IN")
print("1. Address lookup  :", "OK", d["results"][0]["position"] if s == 200 and d.get("results") else "FAILED", s, "" if s == 200 else d)
s, d = get("https://api.tomtom.com/routing/1/calculateRoute/12.9716,77.5946:12.9352,77.6245/json?traffic=true&travelMode=car&routeRepresentation=summaryOnly&computeTravelTimeFor=all")
print("2. Route + traffic :", "OK" if s == 200 else "FAILED", s, d["routes"][0]["summary"] if s == 200 else d)
print("\nBoth OK = live traffic ETAs will work. 403 usually means the key does not have that product enabled in the TomTom dashboard; 401 means a wrong key.")
