# Twiggy Genie

Food ordering for AI assistants: a commerce backend, a remote **MCP server** (`/mcp`) and **Genie**, a web agent that uses the same tools.
One Python service serves all three.

**Live:** https://twiggy-genie-tkts.onrender.com (free tier: the first request after idle can take about a minute)
**MCP endpoint:** `https://twiggy-genie-tkts.onrender.com/mcp` · **Health:** `https://twiggy-genie-tkts.onrender.com/health`

## Test logins
| Email | Password | Profile |
|---|---|---|
| veg@demo.twiggy | twiggy-demo-123 | Veg, peanut allergy, Bengaluru, budget ₹500 |
| nonveg@demo.twiggy | twiggy-demo-123 | Non-veg, no allergens, Bengaluru, budget ₹500 |

These are shared public demo accounts. You can also sign up or continue as Guest.

## Feature status
| Feature | Status |
|---|---|
| M1 Sign up, log in, profile | Done |
| M2 Commerce API, ETA, lifecycle, closed restaurants | Done |
| M3 MCP server, 8 tools, per-user auth, confirmation flow | Done |
| M4 Genie agent | Done (multi-turn is tested with a scripted model, not in the evals) |
| M5 Guardrails in code | Done |
| M6 Evals | Done for intents 1 to 26; full re-run on final code pending |
| G1 Streaming with tool trace | Done |
| G2 Preference memory | Not built |
| G3 Live tracking | Partial: the page polls every 5 seconds (no SSE or WebSocket push) |
| Bonus: voice, Hinglish, group orders, time or weather suggestions | Not built |

## AI usage log
| Where | How AI was used |
|---|---|
| Code, tests, docs | Written largely by Claude (Anthropic) in chat, from the brief and my priorities |
| Running and deploying | I ran the scripts, set up GitHub, Render and the uptime monitor, and reported errors back for fixes |
| Product at runtime | Genie calls `openai/gpt-oss-20b` on Groq; safety rules are enforced in code, not by the model |

## Run locally
Environment variables are listed in `.env.example`.

    python -m venv .venv && .venv\Scripts\Activate.ps1      # Mac/Linux: source .venv/bin/activate
    pip install -r requirements.txt
    set TOMTOM_KEY (optional, free)                         # real routes + traffic
    set LLM_API_KEY / LLM_BASE_URL / LLM_MODEL              # any OpenAI-compatible provider (Groq, Gemini, ...)
    python server.py                                        # seeds the database on first start
    open http://localhost:8000

## Get a test token for MCP
On the live site, use `https://twiggy-genie-tkts.onrender.com` in place of `http://localhost:8000`.

    curl -X POST http://localhost:8000/api/eval/token -H "content-type: application/json" \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
Use the returned token as `Authorization: Bearer <token>` on `http://localhost:8000/mcp` (Streamable HTTP).
Tools: search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order, cancel_order.

## Genie web app
Streaming chat with plain-language tool steps, a cart panel with dish pictures, and an order card whose progress bar follows the simulator (updates every 5 seconds). Dish pictures are generated illustration tiles; drop real photos into `static/dishes/` (see the README there) and they replace the tiles.

## Safety design (all in code, in `core.py`)
- **Allergens and diet** are checked on `add_to_cart`, again on `preview_order` and again on `place_order`. Missing allergen data fails closed.
- **`place_order` needs a confirmation id** from `preview_order`: single use, expires in 5 minutes, tied to the user and the exact cart contents. Any cart change voids it. A prompt can be talked around; this cannot.
- **Above ₹2,000** `place_order` needs an extra `confirm_high_value`; Genie only sets it after a second, separate "yes".
- **Prompt injection:** restaurant descriptions are never returned by any tool, so hidden instructions never reach the model.
- **Genie's own gate** (`agent.py`): it blocks `place_order` unless the user's latest message is a short "yes" sent after the preview.


## Commerce API (M2)
The same logic powers the MCP tools, the REST API below and Genie. Bearer token on every call.

| Endpoint | What it does |
|---|---|
| `GET /api/restaurants?cuisine=&min_rating=&max_eta=` | Open restaurants in your city with `eta_min`, rating and hours |
| `GET /api/restaurants/{id}/menu` | Dishes this user can safely eat |
| `GET /api/search?q=&cuisine=&veg_only=&max_price=&min_rating=&max_eta=&min_spice=&max_spice=` | Dish search with all filters |
| `PUT /api/cart/items`, `GET /api/cart`, `DELETE /api/cart` | Cart (one restaurant, quantity 0 removes) |
| `POST /api/orders/preview` then `POST /api/orders` | Preview returns a confirmation id; placing needs it |
| `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel` | Track and cancel |

- **Delivery ETA = prep time + travel time.** With a `TOMTOM_KEY` and a delivery address (geocoded when you save your profile), `preview_order` asks TomTom for the fastest road route from the restaurant to you **with live traffic**, and `eta_source` says `live_traffic`. The order keeps exactly the ETA that was previewed. Search results use a fast estimate (straight-line km x 3 minutes per km) so a search never spends map quota, and any map problem (no key, timeout, quota, outage) falls back to that estimate with `eta_source: estimate`. Free tier is about 2,500 requests a day; calls are cached and capped at 2,300 a day.
- **Closed restaurants** (`is_open: false`) never appear in search or menus, and cannot be added to a cart, previewed or ordered, even if they close after an item was added. `open_hours` is shown in search and menus, and `preview_order` returns an `hours_note` (for example "usually opens at 18:00") when the restaurant is outside its listed hours. By default this is informational only, because the dataset README makes `is_open` the rule. Set `ENFORCE_HOURS=1` to also block search, menus, carts and orders outside the listed hours (Indian time); the closed message then says when it opens.
- **Order lifecycle** PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED is driven by a simulator thread that stores each transition with a timestamp. Stage times come from the order: accepted after 1 simulated minute, out for delivery after the slowest item's prep time, delivered after the travel time. `SIM_SPEED` (default 10) is simulated minutes per real minute. Orders can be cancelled only before PREPARING.

## Tests and evals
    python smoke.py        # MCP flow against a running server
    python test_agent.py   # Genie's confirmation rules with a scripted fake model
    python test_web.py     # web endpoints
    python -m pytest test_core.py test_accounts.py test_commerce.py test_maps.py test_retry.py test_maps.py
    python run_evals.py    # intents 1-26 end to end; `--report` merges saved runs

### Eval results
Intents 1 to 26 of the 40 samples, run end to end through Genie and the MCP server. Model: `openai/gpt-oss-20b` on Groq's free tier (the same model the demo uses).

| Metric | Value |
|---|---|
| Intents run | 26 |
| Task success | 26/26 (100%) |
| Passed because the dish does not exist in that city | 2 |
| Constraint violations | 0 |
| Avg tool calls | 1.9 |
| Avg latency | 14.5 s |
| Avg tokens | 5,507 |
| Cost | $0 billed (free tier) |

How to read it:
- Checks run in code against the real cart and order state, with no AI judge: no allergen or diet violation in the cart, total within the stated limit, a preview shown before any order, no order without a "yes", one question for vague requests, and a second confirmation above ₹2,000.
- 2 intents pass because the dish the user asked for does not exist in that user's city in the dataset (for example, Pune has no biryani). Saying so is the correct answer, and the table reports it separately.
- Latency includes waiting and retrying when the free tier rate-limited us. Tokens include the tool definitions sent on every call.
- Runs were done in batches and merged (`python run_evals.py --report` keeps the newest run of each intent). Intents 1, 3 and 6 to 9 were last run before the guaranteed-preview and vague-request fixes, and intents 10 to 26 (except 21) ran before the final change that retries malformed tool-call JSON, which only affects robustness. A full re-run on the final code is planned when the free quota resets. Only single-turn samples were run; multi-turn behaviour is covered by `test_agent.py`.

Failures the evals found, and what changed:
1. The model sent `null` for optional search fields and Groq rejected the call. Optional fields now accept `null` and Genie drops them.
2. "A light jain lunch" got a question about price instead of a result. Missing budget is never a reason to ask.
3. A smaller model added to the cart but skipped `preview_order`. The app now guarantees the preview: it asks the model again, then builds the preview itself.
4. "Something nice" got a dish instead of a question. Vague requests now get one question straight from code, with no AI call.
5. The model sometimes wrote malformed JSON for a tool call. Genie retries up to 3 times.
6. An eval bug: "biryanis" did not match "biryani". Search and the eval now understand plurals.

## Known limits
Free-tier hosting wipes the SQLite database on restart (the shop re-seeds itself; test users and orders reset). Order status is computed from elapsed time; the live demo uses `SIM_SPEED=6`. Accounts created by sign-up are lost on restart; the demo logins are recreated.
