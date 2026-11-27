import anyio
from conftest import NOW, make_opp
from mcp import Client

from rfp_agent.mcp_server import build_server
from rfp_agent.tools import Toolbox


def make_server():
    box = Toolbox(opportunities=[make_opp(notice_id="a1")], now=NOW,
                  far=lambda q: {"question": q, "answer_allowed": True, "sections": []})
    return build_server(box)


def test_in_process_mcp_smoke():
    async def run():
        async with Client(make_server()) as client:
            tools = await client.list_tools()
            names = sorted(t.name for t in tools.tools)
            assert names == ["far_lookup", "get_opportunity", "score_opportunity", "search_opportunities"]
            res = await client.call_tool("search_opportunities", {"query": "cloud"})
            assert not res.is_error
            assert res.structured_content["count"] == 1
            res = await client.call_tool("far_lookup", {"question": "what is FAR 52.212-4?"})
            assert res.structured_content["answer_allowed"] is True
            res = await client.call_tool("get_opportunity", {"notice_id": "missing"})
            assert "error" in res.structured_content

    anyio.run(run)
