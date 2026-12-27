"""Accounts, tokens, profile and per-user isolation. Run: python -m pytest -q test_accounts.py"""
import json, os, pytest
import core
core.DB = "test_accounts.db"

@pytest.fixture(autouse=True)
def fresh():
    core.DB = "test_accounts.db"
    if os.path.exists("test_accounts.db"): os.remove("test_accounts.db")
    core.init()
    r = dict(id="r", name="R", city="X", cuisine="c", rating=4, lat=0, lon=0, city_lat=0, city_lon=0, open=True)
    d = dict(id="n", rid="r", name="Nutty", price=100, veg=True, jain=False, egg=False, allergens=["peanut"], spice=1, prep=10)
    with core.db() as c:
        c.execute("INSERT INTO restaurants VALUES('r',?)", (json.dumps(r),)); c.execute("INSERT INTO dishes VALUES('n','r',?)", (json.dumps(d),))

P = {"diet": "veg", "allergens": [], "city": "X", "budget": 300, "address": "1 Main Rd"}

def test_signup_login_logout():
    t, p = core.signup("A@x.com", "longenough", P)
    assert core.auth(t)[1]["address"] == "1 Main Rd"
    with pytest.raises(core.Conflict): core.signup("a@x.com", "longenough", P)
    with pytest.raises(core.AuthError): core.login("a@x.com", "wrongpass1")
    with pytest.raises(core.AuthError): core.login("nobody@x.com", "whatever11")
    t2, _ = core.login("a@x.com", "longenough")
    core.logout(t2)
    assert core.auth(t2) is None and core.auth(t)

def test_validation():
    for bad in ({**P, "diet": "keto"}, {**P, "budget": 5}, {**P, "city": ""}, {**P, "allergens": "peanut"}):
        with pytest.raises(ValueError): core.clean_profile(bad)
    with pytest.raises(ValueError): core.signup("bad-email", "longenough", P)
    with pytest.raises(ValueError): core.signup("b@x.com", "short", P)

def test_expired_token():
    t, _ = core.signup("c@x.com", "longenough", P)
    with core.db() as c: c.execute("UPDATE tokens SET expires=1")
    assert core.auth(t) is None

def test_profile_update_changes_safety_and_isolation():
    ta, _ = core.signup("a@x.com", "longenough", P); tb, _ = core.signup("b@x.com", "longenough", P)
    (ua, pa), (ub, pb) = core.auth(ta), core.auth(tb)
    core.set_item(ua, pa, "n", 1)                                   # no peanut allergy yet: allowed
    core.update_profile(ua, {**P, "allergens": ["peanut"]})
    pa = core.auth(ta)[1]
    with pytest.raises(ValueError): core.preview(ua, pa)            # new allergy blocks the cart at preview
    core.set_item(ua, pa, "n", 0); core.set_item(ub, pb, "n", 1)
    oid = core.place(ub, pb, core.preview(ub, pb)["confirmation_id"])["order_id"]
    with pytest.raises(ValueError): core.track(ua, oid)             # user A cannot see user B's order
    with pytest.raises(ValueError): core.cancel(ua, oid)
