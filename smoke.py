"""Presses the MCP buttons like a real client and prints PASS/FAIL. Run: python smoke.py (server must be running)."""
import asyncio, json, urllib.request
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = "http://localhost:8000"
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}

def get_token():
    req = urllib.request.Request(BASE + "/api/eval/token", json.dumps(PROFILE).encode(), {"content-type": "application/json"})
    return json.load(urllib.request.urlopen(req))["token"]

def check(name, ok, detail=""):
    print(("PASS" if ok else "FAIL"), name, detail)

async def main():
    dishes = json.load(open("data/dishes.json", encoding="utf-8"))
    peanut = next(d for d in dishes if "peanut" in d["allergens"])
    meat = next(d for d in dishes if d["veg_type"] == "nonveg")
    headers = {"Authorization": "Bearer " + get_token()}
    async with streamablehttp_client(BASE + "/mcp", headers=headers) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            async def call(name, **args):
                res = await s.call_tool(name, args)
                text = res.content[0].text if res.content else ""
                return res.isError, (res.structuredContent or text)
            tools = [t.name for t in (await s.list_tools()).tools]
            check("8 tools listed", len(tools) == 8, tools)
            err, out = await call("search_restaurants", max_price=300, max_eta=30, min_spice=3)
            found = out["result"]; check("search finds safe dishes", not err and len(found) > 0, f"{len(found)} found")
            err, out = await call("add_to_cart", dish_id=peanut["id"])
            check("peanut dish blocked", err, out if err else "")
            err, out = await call("add_to_cart", dish_id=meat["id"])
            check("non-veg dish blocked", err, out if err else "")
            err, out = await call("add_to_cart", dish_id=found[0]["dish_id"], quantity=2)
            check("safe dish added", not err and out["total"] > 0, f"total {out['total'] if not err else out}")
            err, out = await call("place_order", confirmation_id="fake")
            check("place_order refused without real id", err)
            err, pv = await call("preview_order")
            check("preview gives confirmation id", not err and pv["confirmation_id"])
            err, out = await call("place_order", confirmation_id=pv["confirmation_id"])
            check("place_order works with real id", not err and out["status"] == "PLACED", out if err else "")
            err, out = await call("place_order", confirmation_id=pv["confirmation_id"])
            check("same id cannot be reused", err)
            if not err: return
            err, out = await call("view_cart"); check("cart empty after order", out["items"] == [])
asyncio.run(main())
