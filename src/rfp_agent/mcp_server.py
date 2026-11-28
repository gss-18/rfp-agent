"""MCP server exposing the four tools over stdio. Run with: uv run rfp-agent-mcp

Uses the official MCP Python SDK (v2, where FastMCP is now called MCPServer).
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rfp_agent.tools import Toolbox


def build_server(toolbox: Toolbox | None = None) -> MCPServer:
    box = toolbox or Toolbox()
    server = MCPServer(
        "rfp-agent",
        instructions="Find SAM.gov contract opportunities, score company fit, and look up the FAR. "
                     "If far_lookup returns answer_allowed=false, say the FAR does not cover the question.",
    )

    @server.tool()
    def search_opportunities(query: str = "", naics: str = "", set_aside: str = "", days: int = 0,
                             limit: int = 20, min_days_left: int = 0, profile_path: str = "") -> dict[str, Any]:
        """Search open SAM.gov notices. query: words that must appear; naics: comma-separated codes or
        prefixes; set_aside: small_business, 8a, wosb, sdvosb, hubzone, or none; days: posted in last N days;
        min_days_left: at least N days before the response deadline; profile_path: a company profile
        (.toml) to rank results by fit score instead of by deadline."""
        return box.call("search_opportunities", {"query": query, "naics": naics, "set_aside": set_aside,
                                                 "days": days, "limit": limit, "min_days_left": min_days_left,
                                                 "profile_path": profile_path})

    @server.tool()
    def get_opportunity(notice_id: str) -> dict[str, Any]:
        """Full details of one notice by notice_id."""
        return box.call("get_opportunity", {"notice_id": notice_id})

    @server.tool()
    def score_opportunity(notice_id: str, profile_path: str) -> dict[str, Any]:
        """Fit score (0-100) with reasons for one notice against a company profile (.toml path)."""
        return box.call("score_opportunity", {"notice_id": notice_id, "profile_path": profile_path})

    @server.tool()
    def far_lookup(question: str) -> dict[str, Any]:
        """FAR sections and passages for a question. answer_allowed=false means the FAR does not cover it."""
        return box.call("far_lookup", {"question": question})

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
