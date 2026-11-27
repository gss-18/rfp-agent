import json

import httpx
import pytest

from rfp_agent.llm import LLMReply, OllamaLLM, RouterLLM, ScriptedLLM, ToolCall, route

NID = "0123456789abcdef0123456789abcdef"


def test_ollama_parses_tool_calls():
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        assert req.url.path == "/api/chat" and body["model"] == "qwen2.5:7b" and body["stream"] is False
        assert body["tools"][0]["function"]["name"] == "far_lookup"
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "far_lookup", "arguments": {"question": "q"}}},
            {"function": {"name": "get_opportunity", "arguments": json.dumps({"notice_id": "x"})}},
            {"function": {"name": "bad", "arguments": "{not json"}},
        ]}})

    llm = OllamaLLM(transport=httpx.MockTransport(handler))
    reply = llm.chat([{"role": "user", "content": "hi"}], [{"function": {"name": "far_lookup"}}])
    assert [c.name for c in reply.tool_calls] == ["far_lookup", "get_opportunity", "bad"]
    assert reply.tool_calls[1].arguments == {"notice_id": "x"} and reply.tool_calls[2].arguments == {}


def test_ollama_plain_answer_and_http_error():
    ok = OllamaLLM(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"message": {"content": "hi"}})))
    assert ok.chat([], []).content == "hi"
    bad = OllamaLLM(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(httpx.HTTPStatusError):
        bad.chat([], [])


def test_scripted_llm():
    llm = ScriptedLLM([LLMReply(tool_calls=[ToolCall("x")]), LLMReply("end")])
    assert llm.chat([{"role": "user", "content": "a"}], []).tool_calls[0].name == "x"
    assert llm.chat([], []).content == "end"
    assert llm.chat([], []).content == "done"  # runs out -> default
    assert len(llm.seen) == 3


@pytest.mark.parametrize("q,tool", [
    ("Which FAR clause covers commercial contract terms?", "far_lookup"),
    ("What does the contracting officer need to do before a small business set-aside?", "far_lookup"),
    ("Find open data analytics opportunities", "search_opportunities"),
    ("Find opportunities about acquisition software", "search_opportunities"),
    (f"Tell me about notice {NID}", "get_opportunity"),
    (f"Is {NID} a good fit for us? Score it.", "score_opportunity"),
])
def test_route(q, tool):
    assert route(q).name == tool


def test_route_none_and_search_terms():
    assert route("hello there") is None
    assert route("Find open data analytics opportunities").arguments["query"] == "data analytics"


def test_router_llm_answers_and_refuses():
    llm = RouterLLM()
    first = llm.chat([{"role": "user", "content": "Which FAR part covers bread?"}], [])
    assert first.tool_calls[0].name == "far_lookup"
    refused = llm.chat([{"role": "tool", "content": json.dumps({"answer_allowed": False})}], [])
    assert "does not cover" in refused.content
    answered = llm.chat([{"role": "tool", "content": json.dumps({"answer_allowed": True})}], [])
    assert answered.content.startswith("Result")
    assert "can't help" in llm.chat([{"role": "user", "content": "hello"}], []).content
