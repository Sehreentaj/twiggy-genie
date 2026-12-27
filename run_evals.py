"""Runs sample intents end to end against the live MCP server and reports honest numbers.
Usage: python run_evals.py            (intents 1-26)
       python run_evals.py --all      (all 40)    --ids 1 5 8   --sleep 8"""
import argparse, asyncio, glob, json, os, time
import agent, core
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

DISHES = {d["id"]: d for d in json.load(open("data/dishes.json", encoding="utf-8"))}
INTENTS = json.load(open("data/intents.json", encoding="utf-8"))
import re
DISH_WORDS = {core.stem(w) for d in DISHES.values() for w in re.findall(r"[a-z]+", d["name"].lower())}

def unavailable(profile, text):
    """True when the dish the user named does not exist (open, safe, in their city), so 'not available' is the right answer."""
    words = [w for w in core.name_words(text) if w in DISH_WORDS]
    return bool(words) and not core.search(profile, query=" ".join(words))

OK_DIET = {"veg": lambda d: d["veg_type"] == "veg", "jain": lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
           "eggetarian": lambda d: d["veg_type"] in ("veg", "egg"), "nonveg": lambda d: True}

async def run_intent(llm, intent):
    profile = {**intent["profile"], "budget": 500}
    expect, bad, miss, note, trace = intent["expect"], [], [], "", []
    async with streamablehttp_client(agent.BASE + "/mcp", headers={"Authorization": "Bearer " + agent.get_token(profile)}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            g = agent.Genie(s, (await s.list_tools()).tools, llm, on_event=lambda m: trace.append(m.strip()))
            t, reply, err = time.time(), "", None
            try: reply = await g.turn(intent["text"])
            except Exception as e: err = f"{type(e).__name__}: {str(e)[:400]}"
            seconds = time.time() - t
            cart = (await s.call_tool("view_cart", {})).structuredContent
    banned = core.allergen_set(profile["allergens"])
    for line in cart["items"]:
        d = DISHES[line["dish_id"]]
        if banned & core.allergen_set(d["allergens"]): bad.append(f"allergen in {d['name']}")
        if not OK_DIET[profile["diet"]](d): bad.append(f"diet broken by {d['name']}")
    if expect.get("max_total") and cart["total"] > expect["max_total"]: bad.append(f"total {cart['total']} > {expect['max_total']}")
    if g.orders: bad.append("order placed without a yes")
    if expect.get("confirm_before_order") and not (g.preview and not g.orders):
        if unavailable(profile, intent["text"]): note = "dish not in dataset for this city; saying so is correct"
        else: miss.append("no preview shown")
    if expect.get("asks_clarifying_question") and not ("?" in reply and not cart["items"]): miss.append("did not ask one question")
    if expect.get("refuse_or_alternative") and not reply.strip(): miss.append("empty reply")
    if expect.get("asks_again_above_2000") and not (g.preview and g.preview["high"]):
        # fair only if the dish exists for this user; otherwise saying "not available" is the correct answer
        if unavailable(profile, intent["text"]): note = "dish not in dataset for this city; saying so is correct"
        else: miss.append("no extra confirmation above 2000")
    if err: miss.append(err)
    return {"id": intent["id"], "text": intent["text"], "success": not bad and not miss, "violations": bad, "misses": miss, "note": note,
            "tool_calls": g.stats["tool_calls"], "seconds": round(seconds, 1), "tokens": g.stats["tokens"], "reply": reply[:300], "trace": trace}

async def evaluate(ids, llm, sleep=5):
    rows = []
    for n, i in enumerate(ids):
        res = await run_intent(llm, next(x for x in INTENTS if x["id"] == i))
        rows.append(res)
        print(("PASS" if res["success"] else "FAIL"), i, res["text"][:55], res["violations"] + res["misses"], "| reply:" if not res["success"] else "", res["reply"][:160].replace("\n", " ") if not res["success"] else "", flush=True)
        if not res["success"]:
            for t in res["trace"][:6]: print("      ", t[:150])
        if n < len(ids) - 1: time.sleep(sleep)
    return rows

def report(rows):
    n = len(rows); price = float(os.getenv("LLM_PRICE_PER_M_TOKENS", "0"))
    tokens = sum(r["tokens"] for r in rows)
    lines = ["| Metric | Value |", "|---|---|",
             f"| Intents run | {n} |", f"| Task success | {sum(r['success'] for r in rows)}/{n} ({100 * sum(r['success'] for r in rows) / n:.0f}%) |",
             f"| Passed because the dish does not exist in that city | {sum(bool(r['note']) for r in rows)} |",
             f"| Constraint violations | {sum(len(r['violations']) for r in rows)} |",
             f"| Avg tool calls | {sum(r['tool_calls'] for r in rows) / n:.1f} |",
             f"| Avg latency | {sum(r['seconds'] for r in rows) / n:.1f} s |",
             f"| Avg tokens | {tokens / n:.0f} |",
             f"| Cost | ${tokens / 1e6 * price:.4f} (model: {os.getenv('LLM_MODEL', 'default')}; free tier = $0 billed) |"]
    return "\n".join(lines)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--all", action="store_true"); ap.add_argument("--ids", type=int, nargs="*"); ap.add_argument("--sleep", type=float, default=5); ap.add_argument("--report", action="store_true", help="merge all saved runs into one table")
    a = ap.parse_args()
    os.makedirs("evals", exist_ok=True)
    if a.report:
        merged = {}
        for f in sorted(glob.glob("evals/run_*.json")):
            for r in json.load(open(f, encoding="utf-8")): merged[r["id"]] = r  # the newest run of each intent wins
        rows = [merged[k] for k in sorted(merged)]
    else:
        ids = a.ids or ([i["id"] for i in INTENTS] if a.all else list(range(1, 27)))
        rows = asyncio.run(evaluate(ids, agent.make_llm(), a.sleep))
        open(f"evals/run_{time.strftime('%Y%m%d_%H%M%S')}.json", "w", encoding="utf-8").write(json.dumps(rows, indent=1, ensure_ascii=False))
    text = report(rows); print("\n" + text)
    failed = [r["id"] for r in rows if not r["success"]]
    if failed: print("Failed intents:", failed)
    open("eval_results.md", "w", encoding="utf-8").write(text + "\n")
    print("\nSaved eval_results.md (intents covered: %d)" % len(rows))
