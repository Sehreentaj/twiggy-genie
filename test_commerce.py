"""M2 Commerce API checks: filters, ETA formula, closed restaurants, order lifecycle. Run: python -m pytest -q test_commerce.py"""
import json, os, time, pytest
import core
core.DB = "test_commerce.db"

def R(id, cuisine, rating, open=True, lon=0.0):
    return dict(id=id, name=id, city="X", cuisine=cuisine, rating=rating, lat=0, lon=lon, city_lat=0, city_lon=0, open=open, hours="10:00-23:00")
def D(id, rid, price, veg=True, spice=1, prep=10):
    return dict(id=id, rid=rid, name=id, price=price, veg=veg, egg=False, jain=False, allergens=[], spice=spice, prep=prep)

@pytest.fixture(autouse=True)
def shop():
    core.DB = "test_commerce.db"
    if os.path.exists("test_commerce.db"): os.remove("test_commerce.db")
    core.init(); core.SIM_SPEED = 10
    with core.db() as c:
        for r in (R("indian", "North Indian", 4.5), R("chinese", "Chinese", 3.5), R("closed", "North Indian", 5.0, open=False), R("far", "Chinese", 4.0, lon=0.1)):
            c.execute("INSERT INTO restaurants VALUES(?,?)", (r["id"], json.dumps(r)))
        for d in (D("paneer", "indian", 250), D("chicken", "indian", 300, veg=False, spice=4), D("noodles", "chinese", 150),
                  D("ghost", "closed", 100), D("faraway", "far", 120)):
            c.execute("INSERT INTO dishes VALUES(?,?,?)", (d["id"], d["rid"], json.dumps(d)))
    uid, p = core.auth(core.new_user({"diet": "nonveg", "allergens": [], "city": "X", "budget": 500}))
    return uid, p

names = lambda xs: sorted(x["dish"] for x in xs)

def test_filters(shop):
    _, p = shop
    assert names(core.search(p, cuisine="chinese")) == ["faraway", "noodles"]
    assert names(core.search(p, veg_only=True, max_eta=20)) == ["noodles", "paneer"]   # chicken is not veg, faraway is too far
    assert names(core.search(p, max_price=200)) == ["faraway", "noodles"]
    assert names(core.search(p, min_rating=4)) == ["chicken", "faraway", "paneer"]
    assert names(core.search(p, min_spice=4)) == ["chicken"]
    assert [r["id"] for r in core.restaurants(p, min_rating=4)] == ["indian", "far"]

def test_search_understands_plurals(shop):
    _, p = shop
    assert names(core.search(p, query="paneers")) == ["paneer"] and names(core.search(p, query="noodle")) == ["noodles"]

def test_eta_is_prep_plus_distance():
    p = {"lat": 0, "lon": 0.1, "city": "X"}                         # 0.1 degree of longitude at the equator = 11.1 km
    assert core.eta(p, R("a", "c", 4), prep=10) == round(10 + 11.1 * 3)  # 3 minutes per km
    assert core.eta({"lat": 0, "lon": 0, "city": "X"}, R("a", "c", 4), prep=25) == 25  # same spot: prep only

def test_closed_restaurant_cannot_take_orders(shop):
    uid, p = shop
    assert "ghost" not in names(core.search(p)) and core.menu(p, "closed") == []
    with pytest.raises(ValueError, match="closed"): core.set_item(uid, p, "ghost", 1)
    core.set_item(uid, p, "paneer", 1)                              # restaurant closes after the item is in the cart
    with core.db() as c:
        r = R("indian", "North Indian", 4.5, open=False); c.execute("UPDATE restaurants SET data=? WHERE id='indian'", (json.dumps(r),))
    with pytest.raises(ValueError, match="closed"): core.preview(uid, p)

def order(uid, p):
    core.set_item(uid, p, "paneer", 1)
    return core.place(uid, p, core.preview(uid, p)["confirmation_id"])["order_id"]

def set_age(oid, seconds):
    with core.db() as c: c.execute("UPDATE orders SET created=? WHERE id=?", (time.time() - seconds, oid))

def test_lifecycle_moves_through_every_stage_in_order(shop):
    uid, p = shop; oid = order(uid, p)
    assert core.track(uid, oid)["status"] == "PLACED"
    set_age(oid, 3 * 60 / 10 + 1);  assert core.track(uid, oid)["status"] == "PREPARING"      # 3 simulated minutes
    set_age(oid, 13 * 60 / 10);     assert core.track(uid, oid)["status"] == "OUT_FOR_DELIVERY"  # past prep time (2 + 10)
    set_age(oid, 600);              t = core.track(uid, oid)
    assert t["status"] == "DELIVERED" and [h["status"] for h in t["history"]] == core.STAGES
    with pytest.raises(ValueError): core.cancel(uid, oid)                                      # too late

def test_hours_note_is_informational():
    from datetime import datetime
    at = lambda h, m=0: datetime(2026, 12, 26, h, m, tzinfo=core.IST)
    assert "18:00" in core.hours_note("18:00-02:00", at(15))                 # night place at 3 PM: opens at 18:00
    assert core.hours_note("18:00-02:00", at(20)) == "" and core.hours_note("18:00-02:00", at(1, 30)) == ""   # past midnight counts as open
    assert "10:00" in core.hours_note("10:00-23:00", at(9)) and core.hours_note("10:00-23:00", at(12)) == ""
    assert core.hours_note("", at(12)) == "" and core.hours_note("late", at(12)) == ""

def test_preview_carries_hours_but_never_blocks(shop):
    uid, p = shop; core.set_item(uid, p, "paneer", 1)
    assert "hours_note" in core.preview(uid, p) and core.search(p)[0]["hours"] == "10:00-23:00"

def test_enforce_hours_setting(shop, monkeypatch):
    from datetime import datetime
    uid, p = shop
    clock = lambda h: (lambda: datetime(2026, 12, 26, h, 0, tzinfo=core.IST))
    core.CLOCK = clock(3)                                            # 3 AM: every fixture restaurant lists 10:00-23:00
    assert "paneer" in names(core.search(p))                          # default (off): is_open is the only rule
    core.set_item(uid, p, "paneer", 1); core.set_item(uid, p, "paneer", 0)
    monkeypatch.setenv("ENFORCE_HOURS", "1")
    assert core.search(p) == [] and core.menu(p, "indian") == [] and core.restaurants(p) == []
    with pytest.raises(ValueError, match="closed right now.*10:00"): core.set_item(uid, p, "paneer", 1)
    core.CLOCK = clock(12)                                            # noon: open again
    assert "paneer" in names(core.search(p)); core.set_item(uid, p, "paneer", 1)
    core.CLOCK = clock(3)                                             # closes after the item is in the cart
    with pytest.raises(ValueError, match="closed right now"): core.preview(uid, p)
    core.CLOCK = lambda: datetime.now(core.IST)

def test_cancel_only_before_preparing(shop):
    uid, p = shop; oid = order(uid, p)
    assert core.cancel(uid, oid)["status"] == "CANCELLED"
    set_age(oid, 600); assert core.track(uid, oid)["status"] == "CANCELLED"                  # simulator leaves cancelled orders alone
    oid2 = order(uid, p); set_age(oid2, 3 * 60 / 10 + 1)
    with pytest.raises(ValueError): core.cancel(uid, oid2)

def test_history_timestamps_increase(shop):
    uid, p = shop; oid = order(uid, p); set_age(oid, 600)       # age it once so every stage is stamped against the same clock
    ats = [h["at"] for h in core.track(uid, oid)["history"][1:]]
    assert ats == sorted(ats) and len(set(ats)) == 4
