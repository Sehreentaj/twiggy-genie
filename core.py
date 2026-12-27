"""Commerce logic. Every safety rule lives here, so MCP, web and evals all obey it."""
import maps
from datetime import datetime, timedelta, timezone
import hashlib, hmac, json, math, os, re, secrets, sqlite3, time

DB = os.getenv("DB_PATH", "twiggy.db")
HIGH_VALUE, TTL = 2000, 300

def db():
    c = sqlite3.connect(DB, timeout=10); c.row_factory = sqlite3.Row
    return c

def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY, rid TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token TEXT UNIQUE, profile TEXT);
        CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, uid TEXT, expires REAL);
        CREATE TABLE IF NOT EXISTS accounts(email TEXT PRIMARY KEY, salt BLOB, hash BLOB, uid TEXT);
        CREATE TABLE IF NOT EXISTS carts(uid TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS confirms(id TEXT PRIMARY KEY, uid TEXT, hash TEXT, expires REAL, used INT DEFAULT 0);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, uid TEXT, data TEXT, created REAL, cancelled INT DEFAULT 0);
        """)

def allergen_set(v):
    if isinstance(v, str): v = v.replace(";", ",").replace("|", ",").split(",")
    alias = {"peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut", "milk": "dairy",
             "eggs": "egg", "nuts": "tree nut", "tree nuts": "tree nut"}
    names = [x.strip().lower().replace("_", " ") for x in v or []]
    return {alias.get(x, x) for x in names if x not in ("", "none")}

DIETS = ("veg", "jain", "eggetarian", "nonveg")

class Conflict(ValueError): pass
class AuthError(ValueError): pass

def _sha(t): return hashlib.sha256(t.encode()).hexdigest()
def _pw(password, salt): return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)

def clean_profile(p):
    """Validate and normalise a profile. Raises ValueError with a message safe to show the user."""
    if not isinstance(p, dict): raise ValueError("Profile must be an object")
    if p.get("diet") not in DIETS: raise ValueError("Diet must be veg, jain, eggetarian or nonveg")
    al = p.get("allergens", [])
    if not isinstance(al, list) or not all(isinstance(a, str) for a in al): raise ValueError("Allergens must be a list of words")
    city = str(p.get("city", "")).strip()
    if not city: raise ValueError("City is required")
    try: budget = int(p.get("budget", 500))
    except (TypeError, ValueError): raise ValueError("Budget must be a number")
    if not 50 <= budget <= 20000: raise ValueError("Budget must be between 50 and 20000")
    out = {"diet": p["diet"], "allergens": [a.strip()[:30] for a in al if a.strip()][:10], "city": city[:40], "budget": budget}
    if str(p.get("address", "")).strip(): out["address"] = str(p["address"]).strip()[:200]
    for k in ("lat", "lon"):
        if isinstance(p.get(k), (int, float)): out[k] = float(p[k])
    return out

def issue_token(uid, days):
    token = secrets.token_urlsafe(32)
    with db() as c:
        c.execute("INSERT INTO tokens VALUES(?,?,?)", (_sha(token), uid, time.time() + days * 86400))
    return token

def new_user(profile):
    """Anonymous user for tests and guests."""
    uid = secrets.token_hex(8)
    with db() as c:
        c.execute("INSERT INTO users VALUES(?,?,?)", (uid, "guest-" + uid, json.dumps(with_location(clean_profile(profile)))))
    return issue_token(uid, 7)

def signup(email, password, profile):
    email = (email or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120: raise ValueError("Enter a valid email")
    if len(password or "") < 8: raise ValueError("Password must be at least 8 characters")
    profile, uid, salt = with_location(clean_profile(profile)), secrets.token_hex(8), os.urandom(16)
    try:
        with db() as c:
            c.execute("INSERT INTO accounts VALUES(?,?,?,?)", (email, salt, _pw(password, salt), uid))
            c.execute("INSERT INTO users VALUES(?,?,?)", (uid, "acct-" + uid, json.dumps(profile)))
    except sqlite3.IntegrityError:
        raise Conflict("That email is already registered. Please log in")
    return issue_token(uid, 30), profile

def login(email, password):
    with db() as c:
        a = c.execute("SELECT * FROM accounts WHERE email=?", ((email or "").strip().lower(),)).fetchone()
        u = c.execute("SELECT profile FROM users WHERE id=?", (a["uid"],)).fetchone() if a else None
    good = hmac.compare_digest(_pw(password or "", a["salt"] if a else b"0" * 16), a["hash"] if a else b"x" * 32)
    if not (a and good): raise AuthError("Wrong email or password")
    return issue_token(a["uid"], 30), json.loads(u["profile"])

def logout(token):
    with db() as c: c.execute("DELETE FROM tokens WHERE hash=?", (_sha(token),))

def auth(token):
    with db() as c:
        r = c.execute("SELECT u.id, u.profile FROM tokens t JOIN users u ON u.id=t.uid WHERE t.hash=? AND t.expires>?",
                      (_sha(token or ""), time.time())).fetchone()
    return (r["id"], json.loads(r["profile"])) if r else None

def update_profile(uid, p):
    p = clean_profile(p)
    with db() as c:
        old = json.loads(c.execute("SELECT profile FROM users WHERE id=?", (uid,)).fetchone()["profile"])
        if p.get("address") != old.get("address"): p.pop("lat", None); p.pop("lon", None)   # new address: old coordinates are stale
        elif "lat" not in p and "lat" in old: p["lat"], p["lon"] = old["lat"], old["lon"]
        p = with_location(p)
        c.execute("UPDATE users SET profile=? WHERE id=?", (json.dumps(p), uid))
    return p

def row(table, id):
    with db() as c:
        r = c.execute(f"SELECT data FROM {table} WHERE id=?", (str(id),)).fetchone()
    if not r: raise ValueError(f"Unknown {table[:-1]}: {id}")
    return json.loads(r["data"])

def violation(profile, dish, extra=()):
    if dish["allergens"] is None: return "allergen information missing"
    bad = allergen_set(dish["allergens"]) & (allergen_set(profile.get("allergens")) | allergen_set(list(extra)))
    if bad: return "contains " + ", ".join(sorted(bad))
    diet = profile.get("diet", "veg")
    if diet == "veg" and not dish["veg"]: return "not vegetarian"
    if diet == "jain" and not (dish["veg"] and dish["jain"]): return "not Jain-friendly"
    if diet == "eggetarian" and not (dish["veg"] or dish["egg"]): return "not eggetarian"

def eta(profile, r, prep):
    """prep time + travel at 20 km/h from the user (city centre if no coordinates)."""
    lat, lon = profile.get("lat", r["city_lat"]), profile.get("lon", r["city_lon"])
    km = 111 * math.hypot(r["lat"] - lat, (r["lon"] - lon) * math.cos(math.radians(lat)))
    return round(prep + km * 3)

IST = timezone(timedelta(hours=5, minutes=30))

CLOCK = lambda: datetime.now(IST)   # tests replace this to fake the time of day

def hours_note(hours, now=None):
    """Empty when the restaurant is inside its listed hours; otherwise a short note.
    Informational only: the dataset's is_open flag stays the rule for taking orders."""
    m = re.fullmatch(r"\s*(\d\d):(\d\d)\s*-\s*(\d\d):(\d\d)\s*", hours or "")
    if not m: return ""
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    t = now or CLOCK(); cur = t.hour * 60 + t.minute
    inside = a <= cur < b if a < b else (cur >= a or cur < b)      # 18:00-02:00 runs past midnight
    return "" if inside else f"Listed hours are {hours}: this restaurant usually opens at {m[1]}:{m[2]}."

def closed_reason(r):
    """'' when the restaurant can take orders. The dataset's is_open flag is always the rule; with ENFORCE_HOURS=1
    the listed opening hours must also match the current time (Indian time)."""
    if not r["open"]: return "Restaurant is closed"
    if os.getenv("ENFORCE_HOURS") == "1" and (note := hours_note(r.get("hours", ""))): return "Restaurant is closed right now. " + note
    return ""

FILLER = {"spicy", "veg", "vegetarian", "nonveg", "non-veg", "jain", "food", "dish", "something", "meal", "light", "mild",
          "hot", "cheap", "order", "lunch", "dinner", "breakfast", "snack", "snacks", "a", "an", "the", "and", "with", "some"}

def stem(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") else w   # biryanis -> biryani, noodles -> noodle

def name_words(query):
    return [stem(w) for w in (query or "").lower().split() if w not in FILLER]

def search(profile, query=None, cuisine=None, max_price=None, min_rating=0, max_eta=None, min_spice=1, max_spice=5, exclude=(), veg_only=False):
    with db() as c:
        rows = c.execute("SELECT d.data d, r.data r FROM dishes d JOIN restaurants r ON r.id=d.rid").fetchall()
    out = []
    for x in rows:
        d, r = json.loads(x["d"]), json.loads(x["r"])
        t = eta(profile, r, d["prep"])
        if (closed_reason(r) or violation(profile, d, exclude)
            or r["city"].lower() != profile.get("city", "").lower()
            or any(w not in d["name"].lower() for w in name_words(query))
            or (cuisine and cuisine.lower() not in r["cuisine"].lower())
            or (veg_only and not d["veg"]) or (max_price and d["price"] > max_price) or r["rating"] < min_rating
            or (max_eta and t > max_eta) or not min_spice <= d["spice"] <= max_spice):
            continue
        out.append({"restaurant_id": r["id"], "restaurant": r["name"], "dish_id": d["id"], "dish": d["name"],
                    "price": d["price"], "eta_min": t, "rating": r["rating"], "spice": str(d["spice"]), "hours": r.get("hours", "")})
    return sorted(out, key=lambda o: (-o["rating"], o["price"]))[:20]

def cart(uid):
    with db() as c:
        r = c.execute("SELECT data FROM carts WHERE uid=?", (uid,)).fetchone()
    return json.loads(r["data"]) if r else {"items": {}, "exclude": []}

def view(uid):
    k, lines, rid = cart(uid), [], None
    for did, qty in k["items"].items():
        d = row("dishes", did); rid = d["rid"]
        lines.append({"dish_id": did, "dish": d["name"], "quantity": qty, "price": d["price"]})
    return {"restaurant_id": rid, "items": lines, "total": sum(l["price"] * l["quantity"] for l in lines)}

def set_item(uid, profile, dish_id, quantity, exclude=()):
    """Sets the quantity (0 removes). Request-level exclusions stick to the cart."""
    k = cart(uid)
    k["exclude"] = sorted(set(k["exclude"]) | allergen_set(list(exclude)))
    if not 0 <= quantity <= 50: raise ValueError("Quantity must be 0 to 50")
    if quantity == 0:
        k["items"].pop(str(dish_id), None)
    else:
        d = row("dishes", dish_id)
        if why := closed_reason(row("restaurants", d["rid"])): raise ValueError(why)
        if why := violation(profile, d, k["exclude"]): raise ValueError(f"Blocked: {why}")
        if any(row("dishes", i)["rid"] != d["rid"] for i in k["items"]):
            raise ValueError("Cart has another restaurant's items. Remove them first")
        k["items"][str(dish_id)] = quantity
    if not k["items"]: k["exclude"] = []
    with db() as c:
        c.execute("REPLACE INTO carts VALUES(?,?)", (uid, json.dumps(k)))
    return view(uid)

def checked(uid, profile):
    v = view(uid)
    if not v["items"]: raise ValueError("Cart is empty")
    if why := closed_reason(row("restaurants", v["restaurant_id"])): raise ValueError(why)
    for l in v["items"]:
        if why := violation(profile, row("dishes", l["dish_id"]), cart(uid)["exclude"]):
            raise ValueError(f"{l['dish']} blocked: {why}")
    return v, hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()

def preview(uid, profile):
    v, h = checked(uid, profile)
    cid = secrets.token_urlsafe(16)
    prep = max(row("dishes", l["dish_id"])["prep"] for l in v["items"])
    mins, src, rt = eta_live(profile, row("restaurants", v["restaurant_id"]), prep)
    CONF_ETA[cid] = (mins, src, rt)
    with db() as c:
        c.execute("INSERT INTO confirms(id,uid,hash,expires) VALUES(?,?,?,?)", (cid, uid, h, time.time() + TTL))
    return {**v, "confirmation_id": cid, "needs_extra_confirmation": v["total"] > HIGH_VALUE,
            "over_default_budget": v["total"] > profile.get("budget", math.inf),
            "eta_min": mins, "eta_source": src, "traffic_delay_min": rt.get("delay_min", 0),
            "hours_note": hours_note(row("restaurants", v["restaurant_id"]).get("hours", ""))}

def place(uid, profile, cid, confirm_high_value=False):
    v, h = checked(uid, profile)
    if v["total"] > HIGH_VALUE and not confirm_high_value:
        raise ValueError(f"Total ₹{v['total']} is above ₹{HIGH_VALUE}. Ask the user again")
    oid = secrets.token_hex(6)
    with db() as c:  # one transaction: an id can be spent only once
        used = c.execute("UPDATE confirms SET used=1 WHERE id=? AND uid=? AND hash=? AND used=0 AND expires>?",
                         (cid, uid, h, time.time())).rowcount
        if not used: raise ValueError("Invalid, expired or stale confirmation id. Call preview_order again")
        c.execute("INSERT INTO orders(id,uid,data,created) VALUES(?,?,?,?)", (oid, uid, json.dumps({**v, "address": profile.get("address", ""), "plan": plan_for(profile, v, CONF_ETA.pop(cid, None)), "status": "PLACED",
                                                              "history": [{"status": "PLACED", "at": round(time.time(), 1)}]}), time.time()))
        c.execute("DELETE FROM carts WHERE uid=?", (uid,))
    return track(uid, oid)

# ---- order lifecycle: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED ----
# A simulator moves each order through the stages and records when. Stage times come from the order itself:
# accepted after 1 simulated minute, preparing from minute 2, out for delivery after the slowest item's prep time,
# delivered after the distance-based travel time. SIM_SPEED = simulated minutes per real minute.
SIM_SPEED = float(os.getenv("SIM_SPEED", "10"))
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

CONF_ETA = {}  # confirmation id -> the ETA the user was shown, so the order keeps exactly that promise

def eta_live(profile, r, prep):
    """(minutes, source, details). A real road route with live traffic when we know where the user is; otherwise the distance formula."""
    if "lat" in profile and "lon" in profile:
        rt = maps.route(r["lat"], r["lon"], profile["lat"], profile["lon"])
        if rt: return round(prep + rt["minutes"]), "live_traffic", rt
    return eta(profile, r, prep), "estimate", {}

def with_location(p):
    """Turn the delivery address into coordinates (if maps are configured) so ETAs can use real routes."""
    if p.get("address") and "lat" not in p and maps.enabled():
        g = maps.geocode(p["address"], p["city"])
        if g: p["lat"], p["lon"] = g
    return p

def plan_for(profile, v, live=None):
    prep = max(row("dishes", l["dish_id"])["prep"] for l in v["items"])
    total, src, rt = live or eta_live(profile, row("restaurants", v["restaurant_id"]), prep)
    return {"ACCEPTED": 1, "PREPARING": 2, "OUT_FOR_DELIVERY": 2 + prep, "DELIVERED": 2 + prep + max(total - prep, 2),
            "eta_min": total, "eta_source": src, "traffic_delay_min": rt.get("delay_min", 0)}

def advance_orders(oid=None):
    """Move orders forward to where the clock says they should be. Called by the simulator thread and on every track."""
    now = time.time()
    with db() as c:
        rows = c.execute("SELECT id, data, created FROM orders WHERE cancelled=0 AND (? IS NULL OR id=?)", (oid, oid)).fetchall()
        for r in rows:
            d = json.loads(r["data"])
            if "plan" not in d or d["status"] == "DELIVERED": continue
            sim_min = (now - r["created"]) / 60 * SIM_SPEED
            reached = max(i for i, st in enumerate(STAGES) if st == "PLACED" or d["plan"][st] <= sim_min)
            for st in STAGES[STAGES.index(d["status"]) + 1: reached + 1]:
                d["history"].append({"status": st, "at": round(r["created"] + d["plan"][st] / SIM_SPEED * 60, 1)})
            if reached > STAGES.index(d["status"]):
                d["status"] = STAGES[reached]
                c.execute("UPDATE orders SET data=? WHERE id=?", (json.dumps(d), r["id"]))

def track(uid, oid):
    advance_orders(oid)
    with db() as c:
        o = c.execute("SELECT * FROM orders WHERE id=? AND uid=?", (oid, uid)).fetchone()
    if not o: raise ValueError("Order not found")
    d = json.loads(o["data"])
    return {"order_id": oid, "status": "CANCELLED" if o["cancelled"] else d["status"], "total": d["total"],
            "eta_min": d["plan"]["eta_min"], "eta_source": d["plan"].get("eta_source", "estimate"), "history": d["history"]}

def list_orders(uid):
    with db() as c: ids = [r["id"] for r in c.execute("SELECT id FROM orders WHERE uid=? ORDER BY created DESC", (uid,))]
    return [track(uid, i) for i in ids]

def clear_cart(uid):
    with db() as c: c.execute("DELETE FROM carts WHERE uid=?", (uid,))
    return view(uid)

def menu(profile, rid):
    r = row("restaurants", rid)
    with db() as c: ds = [json.loads(x["data"]) for x in c.execute("SELECT data FROM dishes WHERE rid=?", (rid,))]
    if closed_reason(r): return []
    return [{"restaurant_id": r["id"], "restaurant": r["name"], "dish_id": d["id"], "dish": d["name"], "price": d["price"],
             "eta_min": eta(profile, r, d["prep"]), "rating": r["rating"], "spice": str(d["spice"]), "hours": r.get("hours", "")} for d in ds if not violation(profile, d)]

def restaurants(profile, cuisine="", min_rating=0, max_eta=0, include_closed=False):
    with db() as c:
        rs = [json.loads(x["data"]) for x in c.execute("SELECT data FROM restaurants")]
        preps = {}
        for x in c.execute("SELECT rid, data FROM dishes"): preps.setdefault(x["rid"], []).append(json.loads(x["data"])["prep"])
    out = []
    for r in rs:
        if r["city"].lower() != profile.get("city", "").lower() or not preps.get(r["id"]): continue
        t = eta(profile, r, sum(preps[r["id"]]) / len(preps[r["id"]]))
        if ((closed_reason(r) and not include_closed) or (cuisine and cuisine.lower() not in r["cuisine"].lower())
                or r["rating"] < min_rating or (max_eta and t > max_eta)): continue
        out.append({"id": r["id"], "name": r["name"], "cuisine": r["cuisine"], "rating": r["rating"], "open": not closed_reason(r),
                    "hours": r.get("hours", ""), "eta_min": t})
    return sorted(out, key=lambda r: -r["rating"])

def cancel(uid, oid):
    if track(uid, oid)["status"] not in ("PLACED", "ACCEPTED"): raise ValueError("Too late to cancel")
    with db() as c:
        c.execute("UPDATE orders SET cancelled=1 WHERE id=? AND uid=?", (oid, uid))
    return track(uid, oid)
