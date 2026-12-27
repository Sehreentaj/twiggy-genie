import os, threading, time, uvicorn
os.environ.setdefault("TWIGGY_URL", f"http://127.0.0.1:{os.getenv('PORT', 8000)}")
from pydantic import BaseModel
from mcp.server.fastmcp import FastMCP, Context
from starlette.responses import JSONResponse
import core

mcp = FastMCP("twiggy", host="0.0.0.0", stateless_http=True)

class Dish(BaseModel):
    restaurant_id: str; restaurant: str; dish_id: str; dish: str
    price: int; eta_min: int; rating: float; spice: str; hours: str = ""
class Line(BaseModel):
    dish_id: str; dish: str; quantity: int; price: int
class Cart(BaseModel):
    restaurant_id: str | None; items: list[Line]; total: int
class Preview(Cart):
    confirmation_id: str; needs_extra_confirmation: bool; over_default_budget: bool
    eta_min: int = 0; eta_source: str = "estimate"; traffic_delay_min: int = 0; hours_note: str = ""
class Order(BaseModel):
    order_id: str; status: str; total: int; eta_min: int = 0; eta_source: str = "estimate"; history: list[dict] = []

def user(ctx: Context):
    u = core.auth(ctx.request_context.request.headers.get("authorization", "").removeprefix("Bearer "))
    if not u: raise ValueError("Unauthorized")
    return u

@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "",
        max_price: float = 0, min_rating: float = 0, max_eta: int = 0,
        min_spice: int = 1, max_spice: int = 5, veg_only: bool = False, exclude_allergens: list[str] = []) -> list[Dish]:
    """Find safe dishes from open restaurants in the user's city. veg_only=true for vegetarian dishes only. query = words from the dish NAME only (e.g. 'paneer'); use the other parameters for spice, price, ETA and cuisine. Leave a filter out or 0/empty to skip it."""
    return core.search(user(ctx)[1], query, cuisine, max_price, min_rating, max_eta, min_spice, max_spice, exclude_allergens, veg_only)

@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> list[Dish]:
    """Up to 20 dishes this user can safely eat at one restaurant."""
    return core.menu(user(ctx)[1], restaurant_id)[:20]

@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1, exclude_allergens: list[str] = []) -> Cart:
    """Set a dish's quantity (0 removes). Pass allergens the user mentions in chat."""
    uid, p = user(ctx)
    return core.set_item(uid, p, dish_id, quantity, exclude_allergens)

@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the cart."""
    return core.view(user(ctx)[0])

@mcp.tool()
def preview_order(ctx: Context) -> Preview:
    """Show this to the user and wait for 'yes' before place_order."""
    return core.preview(*user(ctx))

@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Only after the user says yes. confirm_high_value needs a second yes (above ₹2000)."""
    return core.place(*user(ctx), confirmation_id, confirm_high_value)

@mcp.tool()
def track_order(ctx: Context, order_id: str) -> Order:
    """Current order status."""
    return core.track(user(ctx)[0], order_id)

@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel before preparation starts."""
    return core.cancel(user(ctx)[0], order_id)

@mcp.custom_route("/api/eval/token", methods=["POST"])
async def eval_token(req):
    try: return JSONResponse({"token": core.new_user(await req.json())})
    except Exception as e: return JSONResponse({"error": str(e)}, status_code=400)

import web, api
web.register(mcp)
api.register(mcp)
inner = mcp.streamable_http_app()

async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"].startswith("/mcp"):
        h = dict(scope["headers"]).get(b"authorization", b"").decode()
        if not (h.startswith("Bearer ") and core.auth(h[7:])):
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
    await inner(scope, receive, send)

core.init()
with core.db() as _c:  # free hosts wipe the disk on restart, so rebuild the shop from data/ when it is empty
    if _c.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 0: import seed
def simulator():
    while True:
        try: core.advance_orders()
        except Exception: pass
        time.sleep(2)

if __name__ == "__main__":
    threading.Thread(target=simulator, daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
