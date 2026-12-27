"""Genie retries malformed tool calls but not real errors. No server needed. Run: python -m pytest -q test_retry.py"""
import asyncio, httpx, pytest
from types import SimpleNamespace as NS
from openai import BadRequestError
from openai.types.chat import ChatCompletionMessage as Msg
import agent

def bad(text): return BadRequestError(text, response=httpx.Response(400, request=httpx.Request("POST", "http://x")), body=None)

class Flaky:
    def __init__(self, errors): self.errors, self.n, self.chat = list(errors), 0, NS(completions=self)
    def create(self, **k):
        self.n += 1
        if self.errors: raise self.errors.pop(0)
        return NS(choices=[NS(message=Msg(role="assistant", content="hi"))], usage=None)

def run(llm):
    g = agent.Genie(None, [], llm, "x", on_event=lambda *_: None)
    return asyncio.run(g.turn("hello"))

def test_malformed_tool_call_is_retried(monkeypatch):
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    for text in ("Failed to parse tool call arguments as JSON", "Tool call validation failed: parameters did not match schema", "tool_use_failed"):
        llm = Flaky([bad(text), bad(text)]); assert run(llm) == "hi" and llm.n == 3

def test_other_bad_requests_are_not_retried(monkeypatch):
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    llm = Flaky([bad("This model's maximum context length is exceeded")])
    with pytest.raises(BadRequestError): run(llm)
    assert llm.n == 1
