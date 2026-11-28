"""Pluggable chat LLMs with tool calling.

- OllamaLLM: a local model through Ollama's /api/chat (tool calling supported by llama3.1, qwen2.5).
- ScriptedLLM: replays fixed replies. For tests.
- RouterLLM: a keyword-rule "model" that picks one tool for a question. Offline baseline for evals.
- BriefPolicyLLM: a fixed plan for the brief task (search -> score -> FAR -> write). Offline demo and tests.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from rfp_agent.config import USER_AGENT


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLM(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply: ...


class OllamaLLM:
    def __init__(self, model: str = "qwen2.5:7b", base_url: str = "http://localhost:11434",
                 transport: httpx.BaseTransport | None = None, timeout: float = 300) -> None:
        self.model = model
        self._http = httpx.Client(base_url=base_url, transport=transport, timeout=timeout,
                                  headers={"User-Agent": USER_AGENT})

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        body = {"model": self.model, "messages": messages, "tools": tools, "stream": False,
                "options": {"temperature": 0}}
        resp = self._http.post("/api/chat", json=body)
        resp.raise_for_status()
        msg = resp.json().get("message", {})
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function", {})
            args = fn.get("arguments") or {}
            if isinstance(args, str):  # some models return a JSON string
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append(ToolCall(fn.get("name", ""), args))
        return LLMReply(msg.get("content") or "", calls)


class ScriptedLLM:
    """Returns the given replies in order. Records what it was sent."""

    def __init__(self, replies: list[LLMReply]) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0) if self.replies else LLMReply("done")


_NOTICE = re.compile(r"\b[0-9a-f]{32}\b")
_FAR_WORDS = re.compile(r"\b(far|clause|regulation|subpart|part \d+|contracting officer|52\.\d|acquisition)\b", re.I)
_SCORE_WORDS = re.compile(r"\b(score|fit|good match|should we bid|go/no-go|qualify)\b", re.I)
_SEARCH_WORDS = re.compile(r"\b(find|search|list|show|any|opportunit\w*|solicitations?|notices?)\b", re.I)


def route(question: str, profile_path: str = "examples/atlanta_it_profile.toml") -> ToolCall | None:
    """Pick one tool for a question with simple rules. Order matters: most specific first."""
    notice = _NOTICE.search(question)
    if notice and _SCORE_WORDS.search(question):
        return ToolCall("score_opportunity", {"notice_id": notice.group(0), "profile_path": profile_path})
    if notice:
        return ToolCall("get_opportunity", {"notice_id": notice.group(0)})
    asks_search = re.match(r"\s*(find|search|list|show)\b", question, re.I)
    if _FAR_WORDS.search(question) and not asks_search:
        return ToolCall("far_lookup", {"question": question})
    if _SEARCH_WORDS.search(question):
        return ToolCall("search_opportunities", {"query": _search_terms(question)})
    return None


def _search_terms(question: str) -> str:
    stop = {"find", "search", "list", "show", "any", "me", "for", "the", "a", "an", "open", "opportunities",
            "opportunity", "solicitations", "solicitation", "notices", "notice", "contracts", "contract",
            "about", "in", "on", "with", "are", "there", "what", "please"}
    words = re.findall(r"[a-z0-9]+", question.lower())
    return " ".join(w for w in words if w not in stop)[:80]


class RouterLLM:
    """Offline stand-in: one tool call chosen by `route`, then a short answer built from the result."""

    def __init__(self, profile_path: str = "examples/atlanta_it_profile.toml") -> None:
        self.profile_path = profile_path

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        last = messages[-1]
        if last["role"] == "tool":
            result = json.loads(last["content"])
            if result.get("answer_allowed") is False:
                return LLMReply("The FAR does not cover this question, so I will not answer it.")
            return LLMReply(f"Result: {json.dumps(result)[:300]}")
        call = route(last.get("content", ""), self.profile_path)
        return LLMReply(tool_calls=[call]) if call else LLMReply("I can't help with that using my tools.")


class BriefPolicyLLM:
    """Offline stand-in for the brief task. Follows a fixed plan using the profile in the first message:
    search all open notices ranked by fit (only those with enough days left) -> score the top results ->
    one FAR lookup on the set-aside rules -> final note."""

    def __init__(self, max_candidates: int = 5) -> None:
        self.max_candidates = max_candidates

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        profile = json.loads(messages[1]["content"].split("PROFILE_JSON:", 1)[1])
        done = [m for m in messages if m["role"] == "tool"]
        names = [m.get("tool_name") for m in done]
        if "search_opportunities" not in names:
            return LLMReply(tool_calls=[ToolCall("search_opportunities", {
                "profile_path": profile["profile_path"], "limit": self.max_candidates,
                "min_days_left": profile.get("min_days_to_deadline", 0)})])
        search = json.loads(done[names.index("search_opportunities")]["content"])
        scored = names.count("score_opportunity")
        candidates = [r["notice_id"] for r in search.get("results", [])][: self.max_candidates]
        if scored < len(candidates):
            return LLMReply(tool_calls=[ToolCall("score_opportunity", {
                "notice_id": candidates[scored], "profile_path": profile["profile_path"]})])
        if "far_lookup" not in names:
            q = "When must a contracting officer set aside an acquisition for small business concerns?"
            return LLMReply(tool_calls=[ToolCall("far_lookup", {"question": q})])
        return LLMReply(f"Reviewed {len(candidates)} opportunities for {profile['name']}. "
                        "Decisions follow the fit score; see the evidence tables below.")
