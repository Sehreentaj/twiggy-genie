"""Tests Genie's ordering rules with a scripted fake AI (no API key). Server must be running."""
import asyncio, json
from types import SimpleNamespace as NS
from openai.types.chat import ChatCompletionMessage as Msg, ChatCompletionMessageToolCall as TC
from openai.types.chat.chat_completion_message_tool_call import Function
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
import agent

def call(name, **a): return Msg(role="assistant", tool_calls=[TC(id="1", type="function", function=Function(name=name, arguments=json.dumps(a)))])
def say(t): return Msg(role="assistant", content=t)
def last_tool(msgs): return json.loads([m for m in msgs if m["role"] == "tool"][-1]["content"])

class Fake:
    def __init__(self, steps): self.steps = list(steps); self.chat = NS(completions=self)
    def create(self, model, messages, tools): return NS(choices=[NS(message=self.steps.pop(0)(messages))], usage=None)

ok = lambda n, c: print("PASS" if c else "FAIL", n)

async def main():
    p = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    async with streamablehttp_client(agent.BASE + "/mcp", headers={"Authorization": "Bearer " + agent.get_token(p)}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            dish = {}
            def pick(m): dish["id"] = last_tool(m)["result"][0]["dish_id"]; return call("add_to_cart", dish_id=dish["id"])
            g = agent.Genie(s, (await s.list_tools()).tools, None, "x", on_event=lambda *_: None)
            async def turn(text, *steps):
                g.llm = Fake(steps); await g.turn(text)
            place = lambda cid=None: (lambda m: call("place_order", confirmation_id=cid or g.preview["id"]))
            preview_steps = (lambda m: call("preview_order"), lambda m: say("Say yes to confirm"))

            await turn("order something veg under 300", lambda m: call("search_restaurants", max_price=300), pick, *preview_steps)
            ok("preview created, nothing ordered", g.preview and not g.orders)
            await turn("make it two", lambda m: call("add_to_cart", dish_id=dish["id"], quantity=2), *preview_steps)
            await turn("what is the weather", place(), lambda m: say("blocked"))
            ok("place_order blocked without yes", not g.orders)
            await turn("yes", place("fake"), lambda m: say("blocked"))
            ok("place_order blocked with wrong id", not g.orders)
            await turn("yes", place(), lambda m: say("blocked"))
            ok("stale yes blocked: it did not answer the preview", not g.orders)
            await turn("ok show it again", *preview_steps)
            await turn("yes", place(), lambda m: say("Placed!"))
            ok("order placed after a yes that answers the preview", len(g.orders) == 1)

            await turn("make it forty", lambda m: call("add_to_cart", dish_id=dish["id"], quantity=40), *preview_steps)
            await turn("yes", place(), lambda m: say("Please confirm again"))
            ok("above 2000: first yes not enough", len(g.orders) == 1)
            await turn("yes", place(), lambda m: say("Placed"))
            ok("above 2000: second yes works", len(g.orders) == 2)
            await turn("make it two", lambda m: call("add_to_cart", dish_id=dish["id"], quantity=2), *preview_steps)
            await turn("paneer noodles would be better", lambda m: call("search_restaurants", query="noodles"), lambda m: say("None found"))
            await turn("yes", place(), lambda m: say("blocked"))
            ok("the screenshot case: yes after an unrelated reply does not order", len(g.orders) == 2)
            g2 = agent.Genie(s, (await s.list_tools()).tools, Fake([]), "x", on_event=lambda *_: None)   # Fake([]) would crash if the AI were called
            ok("vague request gets one question, no AI call", "mood for" in await g2.turn("something nice") and "empty" in await g2.turn("make it two"))
            g3 = agent.Genie(s, (await s.list_tools()).tools, None, "x", on_event=lambda *_: None)
            g3.llm = Fake([lambda m: call("search_restaurants", max_price=300), pick, lambda m: say("Added! Want to see the preview?"),
                           lambda m: say("Still no preview, sorry")])         # the model skips preview_order twice
            reply = await g3.turn("light lunch")
            ok("preview is guaranteed after a cart change", g3.preview is not None and 'Reply "yes"' in reply and not g3.orders)
            ok("yes detector", agent.is_yes("yes") and agent.is_yes("Yes, place it") and not agent.is_yes("yes but no onions"))
asyncio.run(main())
