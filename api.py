"""REST Commerce API. Same core functions as the MCP tools, plain HTTP + JSON, bearer token per user."""
import json
from starlette.responses import JSONResponse
import core

def register(mcp):
    def endpoint(fn):
        async def handler(req):
            try:
                u = core.auth(req.headers.get("authorization", "").removeprefix("Bearer "))
                if not u: return JSONResponse({"error": "unauthorized"}, status_code=401)
                raw = await req.body()
                return JSONResponse(fn(u[0], u[1], req, json.loads(raw) if raw else {}))
            except ValueError as e:  # includes bad JSON and bad numbers
                msg = str(e); return JSONResponse({"error": msg}, status_code=404 if msg.startswith("Unknown") or "not found" in msg else 400)
        return handler

    q = lambda r, k, d="": r.query_params.get(k, d)
    n = lambda r, k, d=0: float(r.query_params.get(k, d))
    route = lambda path, method, fn: mcp.custom_route(path, methods=[method])(endpoint(fn))

    route("/api/restaurants", "GET", lambda uid, p, r, b: core.restaurants(p, q(r, "cuisine"), n(r, "min_rating"), int(n(r, "max_eta")), q(r, "include_closed") == "true"))
    route("/api/restaurants/{rid}/menu", "GET", lambda uid, p, r, b: core.menu(p, r.path_params["rid"]))
    route("/api/search", "GET", lambda uid, p, r, b: core.search(p, q(r, "q"), q(r, "cuisine"), n(r, "max_price"), n(r, "min_rating"), int(n(r, "max_eta")),
                                                           int(n(r, "min_spice", 1)), int(n(r, "max_spice", 5)), (), q(r, "veg_only") == "true"))
    route("/api/cart/items", "PUT", lambda uid, p, r, b: core.set_item(uid, p, b.get("dish_id"), int(b.get("quantity", 1)), b.get("exclude_allergens", [])))
    route("/api/cart", "DELETE", lambda uid, p, r, b: core.clear_cart(uid))
    route("/api/orders/preview", "POST", lambda uid, p, r, b: core.preview(uid, p))
    route("/api/orders", "POST", lambda uid, p, r, b: core.place(uid, p, b.get("confirmation_id"), bool(b.get("confirm_high_value"))))
    route("/api/orders", "GET", lambda uid, p, r, b: core.list_orders(uid))
    route("/api/orders/{oid}", "GET", lambda uid, p, r, b: core.track(uid, r.path_params["oid"]))
    route("/api/orders/{oid}/cancel", "POST", lambda uid, p, r, b: core.cancel(uid, r.path_params["oid"]))
