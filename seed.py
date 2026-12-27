import json, pathlib, core
HERE = pathlib.Path(__file__).parent
core.init()
R = json.load(open(HERE / "data/restaurants.json", encoding="utf-8")); D = json.load(open(HERE / "data/dishes.json", encoding="utf-8"))
rs = [{"id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"], "rating": r["rating"],
       "lat": r["lat"], "lon": r["lng"], "open": r["is_open"] is True, "hours": r["open_hours"]} for r in R]
with core.db() as c:
    for r in rs:
        same = [x for x in rs if x["city"] == r["city"]]
        r["city_lat"] = sum(x["lat"] for x in same) / len(same); r["city_lon"] = sum(x["lon"] for x in same) / len(same)
        c.execute("REPLACE INTO restaurants VALUES(?,?)", (r["id"], json.dumps(r)))
    for d in D:
        x = {"id": d["id"], "rid": d["restaurant_id"], "name": d["name"], "price": d["price"],
             "veg": d["veg_type"] == "veg", "egg": d["veg_type"] == "egg", "jain": d["jain_friendly"] is True,
             "allergens": d["allergens"], "spice": d["spice_level"], "prep": d["prep_minutes"]}
        c.execute("REPLACE INTO dishes VALUES(?,?,?)", (x["id"], x["rid"], json.dumps(x)))
print(len(rs), "restaurants,", len(D), "dishes")
