"""Checks the web endpoints with a scripted fake AI (no API key). Run: python test_web.py"""
import json, threading, time, urllib.request
from types import SimpleNamespace as NS
import uvicorn
from openai.types.chat import ChatCompletionMessage as Msg, ChatCompletionMessageToolCall as TC
from openai.types.chat.chat_completion_message_tool_call import Function
import server, web, agent

def call(n, **a): return Msg(role="assistant", tool_calls=[TC(id="1", type="function", function=Function(name=n, arguments=json.dumps(a)))])
class Fake:
    def __init__(s): s.chat = NS(completions=s)
    def create(s, model, messages, tools):
        stage = 0
        for m in reversed(messages):
            if m["role"] == "user": break
            stage += m["role"] == "tool"
        last = [m for m in messages if m["role"] == "user"][-1]["content"]
        if last == "yes" and stage == 0: return NS(choices=[NS(message=call("place_order", confirmation_id=agent_state()["id"]))], usage=None)
        if stage == 0: return NS(choices=[NS(message=call("search_restaurants", max_price=300))], usage=None)
        if stage == 1 and last != "yes":
            res = json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])
            return NS(choices=[NS(message=call("add_to_cart", dish_id=res["result"][0]["dish_id"]))], usage=None)
        if stage == 2 and last != "yes": return NS(choices=[NS(message=call("preview_order"))], usage=None)
        return NS(choices=[NS(message=Msg(role="assistant", content="Say yes to confirm." if last != "yes" else "Placed!"))], usage=None)
agent_state = lambda: web.SESSIONS[token]["preview"]
web.make_llm = lambda: Fake()

PORT = 8765
agent.BASE = f"http://127.0.0.1:{PORT}"
threading.Thread(target=lambda: uvicorn.run(server.app, port=PORT, log_level="error"), daemon=True).start(); time.sleep(2)

def post(path, body, tok=None):
    h = {"content-type": "application/json", **({"authorization": "Bearer " + tok} if tok else {})}
    return urllib.request.urlopen(urllib.request.Request(agent.BASE + path, json.dumps(body).encode(), h)).read().decode()
def events(raw): return [json.loads(l[6:]) for l in raw.split("\n\n") if l.startswith("data: ")]
ok = lambda n, c: print("PASS" if c else "FAIL", n)

token = json.loads(post("/api/eval/token", {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}))["token"]
ok("page served", b"Twiggy" in urllib.request.urlopen(agent.BASE + "/").read())
ev = events(post("/api/chat", {"message": "order something under 300"}, token))
kinds = [e["type"] for e in ev]
ok("trace + reply + cart events", "trace" in kinds and "reply" in kinds and kinds[-1] == "cart")
ok("cart has items, no order yet", ev[-1]["cart"]["items"] and not ev[-1]["orders"])
ev = events(post("/api/chat", {"message": "yes"}, token))
ok("order placed after yes, cart cleared", ev[-1]["orders"][0]["status"] == "PLACED" and not ev[-1]["cart"]["items"])
acct = json.loads(post("/api/signup", {"email": "t@x.com", "password": "longenough", "profile": {"diet": "jain", "allergens": [], "city": "Pune", "budget": 400, "address": "5 Hill St"}}))
ok("signup returns token", bool(acct["token"]))
try: post("/api/signup", {"email": "t@x.com", "password": "longenough", "profile": {"diet": "jain", "city": "Pune"}}); ok("duplicate email rejected", False)
except urllib.error.HTTPError as e: ok("duplicate email rejected", e.code == 409)
try: post("/api/login", {"email": "t@x.com", "password": "wrong-password"}); ok("wrong password rejected", False)
except urllib.error.HTTPError as e: ok("wrong password rejected", e.code == 401)
ok("login works", bool(json.loads(post("/api/login", {"email": "t@x.com", "password": "longenough"}))["token"]))
try: post("/api/eval/token", {"diet": "keto", "allergens": [], "city": "Pune"}); ok("bad profile rejected", False)
except urllib.error.HTTPError as e: ok("bad profile rejected", e.code == 400)
def call_api(method, path, body=None, tok=token):
    r = urllib.request.Request(agent.BASE + path, json.dumps(body).encode() if body is not None else None, {"content-type": "application/json", "authorization": "Bearer " + tok}, method=method)
    return json.loads(urllib.request.urlopen(r).read())
rs = call_api("GET", "/api/restaurants?min_rating=4")
ok("REST: restaurants list with eta", rs and all(r["rating"] >= 4 and r["eta_min"] > 0 for r in rs))
menu = call_api("GET", "/api/restaurants/" + rs[0]["id"] + "/menu")
ok("REST: menu is safe for the user", all(m["restaurant_id"] == rs[0]["id"] for m in menu))
found = call_api("GET", "/api/search?veg_only=true&max_price=300&max_eta=60")
ok("REST: search with filters", found and all(f["price"] <= 300 and f["eta_min"] <= 60 for f in found))
call_api("PUT", "/api/cart/items", {"dish_id": found[0]["dish_id"], "quantity": 2})
pv = call_api("POST", "/api/orders/preview", {})
placed = call_api("POST", "/api/orders", {"confirmation_id": pv["confirmation_id"]})
ok("REST: order placed from preview", placed["status"] == "PLACED" and placed["eta_min"] > 0)
ok("REST: order readable by its owner", call_api("GET", "/api/orders/" + placed["order_id"])["order_id"] == placed["order_id"])
other = json.loads(post("/api/eval/token", {"diet": "veg", "allergens": [], "city": "Pune"}))["token"]
try: call_api("GET", "/api/orders/" + placed["order_id"], tok=other); ok("REST: other user cannot read it", False)
except urllib.error.HTTPError as e: ok("REST: other user cannot read it", e.code == 404)
try: call_api("POST", "/api/orders", {"confirmation_id": "fake"}); ok("REST: fake confirmation id rejected", False)
except urllib.error.HTTPError as e: ok("REST: fake confirmation id rejected", e.code == 400)
try: post("/api/chat", {"message": "hi"}, "bad-token"); ok("bad token rejected", False)
except urllib.error.HTTPError as e: ok("bad token rejected", e.code == 401)
