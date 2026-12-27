"""Genie web backend: serves the page and streams chat events. Uses the same MCP tools as any other client."""
import asyncio, json, pathlib, time
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
import agent, core
from agent import make_llm

SESSIONS, LIMIT = {}, 40  # per-token chat state; demo cap protects the free AI quota

def bearer(req): return req.headers.get("authorization", "").removeprefix("Bearer ")

def register(mcp):
    @mcp.custom_route("/", methods=["GET"])
    async def home(req):
        here = pathlib.Path(__file__).parent
        page = next((p for p in (here / "static" / "index.html", here / "index.html") if p.exists()), None)   # root copy: tolerate a flattened upload
        return FileResponse(page) if page else JSONResponse({"error": "page not found"}, status_code=404)

    def fail(e):
        code = 409 if isinstance(e, core.Conflict) else 401 if isinstance(e, core.AuthError) else 400
        return JSONResponse({"error": str(e)}, status_code=code)

    async def body(req):
        try: return await req.json()
        except Exception: raise ValueError("Send a JSON body")

    @mcp.custom_route("/api/signup", methods=["POST"])
    async def signup(req):
        try:
            b = await body(req); token, p = core.signup(b.get("email"), b.get("password"), b.get("profile"))
            return JSONResponse({"token": token, "profile": p, "email": b["email"].strip().lower()})
        except ValueError as e: return fail(e)

    FAILS = {}  # email -> recent failed login times; 5 misses locks that email for 5 minutes
    @mcp.custom_route("/api/login", methods=["POST"])
    async def login(req):
        try:
            b = await body(req); key = str(b.get("email", "")).strip().lower()
            FAILS[key] = [t for t in FAILS.get(key, []) if time.time() - t < 300]
            if len(FAILS[key]) >= 5: return JSONResponse({"error": "Too many attempts. Try again in a few minutes"}, status_code=429)
            try: token, p = core.login(b.get("email"), b.get("password"))
            except core.AuthError: FAILS[key].append(time.time()); raise
            return JSONResponse({"token": token, "profile": p, "email": key})
        except ValueError as e: return fail(e)

    @mcp.custom_route("/api/logout", methods=["POST"])
    async def logout(req):
        core.logout(bearer(req)); return JSONResponse({"ok": True})

    @mcp.custom_route("/api/profile", methods=["GET", "PUT"])
    async def profile(req):
        u = core.auth(bearer(req))
        if not u: return JSONResponse({"error": "unauthorized"}, status_code=401)
        if req.method == "GET": return JSONResponse(u[1])
        try: return JSONResponse(core.update_profile(u[0], await body(req)))
        except ValueError as e: return fail(e)

    @mcp.custom_route("/static/{path:path}", methods=["GET"])
    async def static(req):
        base = (pathlib.Path(__file__).parent / "static").resolve()
        f = (base / req.path_params["path"]).resolve()
        if base not in f.parents or not f.is_file(): return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(f)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(req): return JSONResponse({"ok": True})

    @mcp.custom_route("/api/cart", methods=["GET"])
    async def cart(req):
        u = core.auth(bearer(req))
        return JSONResponse(core.view(u[0]) if u else {"error": "unauthorized"}, status_code=200 if u else 401)

    @mcp.custom_route("/api/chat", methods=["POST"])
    async def chat(req):
        token, u = bearer(req), core.auth(bearer(req))
        text = ((await req.json()).get("message") or "").strip()[:500]
        if not u or not text: return JSONResponse({"error": "unauthorized or empty"}, status_code=401 if not u else 400)
        st = SESSIONS.setdefault(token, {"messages": None, "turn_no": 0, "preview": None, "orders": [], "n": 0})
        if st["n"] >= LIMIT: return JSONResponse({"error": "Demo message limit reached"}, status_code=429)
        st["n"] += 1
        q = asyncio.Queue()

        async def work():
            try:
                async with streamablehttp_client(agent.BASE + "/mcp", headers={"Authorization": "Bearer " + token}) as (r, w, _):
                    async with ClientSession(r, w) as s:
                        await s.initialize()
                        g = agent.Genie(s, (await s.list_tools()).tools, make_llm(), on_event=lambda m: q.put_nowait({"type": "trace", "text": m.strip()}))
                        if not st["messages"]:
                            p = u[1]
                            g.messages.append({"role": "system", "content": f"User profile: diet {p['diet']}, allergens {p['allergens'] or 'none'}, default budget Rs {p['budget']}, city {p['city']}."})
                        if st["messages"]: g.messages, g.turn_no, g.preview, g.orders, g.touched_cart = st["messages"], st["turn_no"], st["preview"], st["orders"], st.get("touched", False)
                        try: reply = await g.turn(text)
                        finally: st.update(messages=g.messages, turn_no=g.turn_no, preview=g.preview, orders=g.orders, touched=g.touched_cart)
                        q.put_nowait({"type": "reply", "text": reply})
                q.put_nowait({"type": "cart", "cart": core.view(u[0]), "orders": [core.track(u[0], o) for o in st["orders"]]})
            except Exception as e:
                q.put_nowait({"type": "error", "text": f"The AI service failed ({type(e).__name__}). Please send your message again."})
            q.put_nowait(None)

        async def stream():
            asyncio.create_task(work())
            while (ev := await q.get()) is not None: yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream")
