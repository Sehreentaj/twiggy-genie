# Architecture

One Python service serves three things from the same logic: the **Commerce API** (REST), the **MCP server** (`/mcp`, Streamable HTTP) and **Genie** (web page plus streaming chat).

```
Browser (Genie page) --SSE--> web.py --MCP over HTTP--> /mcp --+
Any MCP client (Claude Desktop, Inspector, judges' agent) ----> /mcp --+--> core.py --> SQLite
REST clients ---------------------------> api.py ---------------------+       |
                                                                        maps.py --> TomTom (optional)
```

| File | Role |
|---|---|
| `core.py` | All business rules: search, cart, preview, place, order simulator, accounts, safety checks |
| `server.py` | MCP tools with typed input and output schemas, bearer-token auth, test-token endpoint, simulator thread |
| `api.py` | REST Commerce API over the same `core` functions |
| `agent.py` | Genie: LLM tool-calling loop plus the code-level ordering rules |
| `web.py`, `static/index.html` | Chat page, streaming endpoint, accounts and profile endpoints |
| `maps.py` | Address lookup and live-traffic routes, always fail-safe |
| `seed.py` | Loads the dataset into SQLite (runs automatically on an empty database) |

## Why the safety rules live in code
A prompt is a request to the model. Code is a guarantee. Every rule that matters is enforced where the data changes, so it holds for any client, any model and any injected text:
- **Allergens and diet** are checked in `add_to_cart`, again in `preview_order` and again in `place_order`. Missing allergen data fails closed. Profile edits apply immediately because the profile is read on every call.
- **Confirmation id** (`preview_order` -> `place_order`): single use, expires in 5 minutes, bound to the user and a hash of the exact cart. Any cart change voids it. The spend is one atomic `UPDATE ... WHERE used=0`, so two requests cannot use one id.
- **Above ₹2,000** `place_order` needs `confirm_high_value`. Genie only sets it after a second, separate "yes".
- **Prompt injection:** restaurant descriptions are never returned by any tool. Tool output is also labelled as data in Genie's instructions.
- **Per-user isolation:** carts and orders are keyed by user id; tracking or cancelling another user's order returns "not found".
- **Genie's own gate:** `place_order` is only allowed if the user's latest message is a short "yes" that directly answers the message showing the preview. A "yes" after an unrelated reply does not count.

## How Genie decides to ask or act
- Vague first requests ("something nice", "make it two" with an empty cart) get one question straight from code, with no AI call.
- Everything else acts: missing budget or taste is never a reason to ask. Genie searches, picks the best-rated match and previews it.
- After any cart change a preview is guaranteed: the model is asked once, then the app builds the preview itself.

## Data model (SQLite)
`restaurants`, `dishes` (JSON documents seeded from the dataset); `users` (profile), `accounts` (hashed password), `tokens` (hashed, with expiry); `carts` (one per user); `confirms`; `orders` (JSON with plan, status and history).

## Delivery ETA
ETA = prep time + travel time. With a `TOMTOM_KEY` and a geocoded delivery address, `preview_order` uses the fastest road route with live traffic. Without them, or on any map failure, it falls back to straight-line distance x 3 minutes per km. Search results always use the fast estimate so a search never spends map quota. The order keeps the ETA that was previewed.

## Order lifecycle
A simulator thread moves each order through PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED and stores each transition with a timestamp. Stage times come from the order (slowest item's prep time, route travel time); `SIM_SPEED` sets simulated minutes per real minute. Tracking also advances the order, so state is correct even if the thread is not running.

## Closed restaurants
`is_open: false` is the rule from the dataset: such restaurants never show up and cannot take orders. Listed opening hours are shown, and `preview_order` returns an `hours_note`. `ENFORCE_HOURS=1` makes hours binding too; it is off by default because tests can run at any time of day.

## Trade-offs and known limits
- SQLite on a free host is wiped on restart; the shop re-seeds itself, but accounts and orders reset.
- Straight-line ETA is a rough fallback; live traffic needs a TomTom key and an address.
- The free LLM tier is rate limited; the MCP server and REST API do not depend on it.
- Single process, so per-session chat state is in memory.
