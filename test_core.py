import json, os, pytest
import core
core.DB = "test_core.db"

def test_guardrails_and_confirmation():
    core.DB = "test_core.db"
    core.init()
    r = dict(id="r", name="R", city="X", cuisine="c", rating=4, lat=0, lon=0, city_lat=0, city_lon=0, open=True)
    d = dict(id="a", rid="r", name="A", price=1500, veg=True, jain=False, egg=False, allergens=[], spice=1, prep=10)
    with core.db() as c:
        c.execute("REPLACE INTO restaurants VALUES('r',?)", (json.dumps(r),))
        for x in (d, {**d, "id": "p", "allergens": ["peanuts"]}):
            c.execute("REPLACE INTO dishes VALUES(?,'r',?)", (x["id"], json.dumps(x)))
    p = {"diet": "veg", "allergens": ["peanut"], "city": "X"}
    uid, p = core.auth(core.new_user(p))
    with pytest.raises(ValueError): core.set_item(uid, p, "p", 1)
    core.set_item(uid, p, "a", 1)
    old = core.preview(uid, p)["confirmation_id"]
    core.set_item(uid, p, "a", 2)
    with pytest.raises(ValueError): core.place(uid, p, old, True)      # cart changed
    new = core.preview(uid, p)["confirmation_id"]
    with pytest.raises(ValueError): core.place(uid, p, new)            # above 2000
    assert core.place(uid, p, new, True)["status"] == "PLACED"
    with pytest.raises(ValueError): core.place(uid, p, new, True)      # reuse
