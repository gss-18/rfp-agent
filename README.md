# rfp-agent

An agent that helps a small company find US federal contracts worth bidding on.

It does three things:

1. **Finds opportunities.** It pulls contract notices from SAM.gov and keeps the ones still open.
2. **Scores fit.** It gives each notice a 0-100 fit score for a company, with plain reasons.
3. **Looks up the FAR.** It finds the Federal Acquisition Regulation sections for a question,
   and it **refuses** when the FAR does not cover the question.

The tools run as an MCP server, so any MCP client (Claude Desktop, Claude Code, others) can use them.
A small agent loop can also use them with a local model (Ollama) to write a go/no-go brief.

## Architecture

```
SAM.gov API (key)  ─┐
                    ├─> store.py ─> data/opportunities.jsonl ─┐
Public CSV (no key) ┘   (normalize, merge, keep open)         │
                                                              ├─> tools.py ─┬─> mcp_server.py (stdio)
CompanyProfile (.toml) ─> scoring.py (rule-based 0-100) ──────┤             └─> agent.py (LLM loop) ─> brief.md
                                                              │
abstain-rag FAR index ─> far_tool.py (floor + margin gates) ──┘
```

| Module | Job |
|---|---|
| `sam_client.py` | SAM.gov API client. Key from Keychain or `SAM_API_KEY`. Caches every response. Daily call budget. |
| `store.py` | Loads the public CSV extract, merges with API data, keeps open notices, saves jsonl. |
| `models.py` | The `Opportunity` dataclass and set-aside code mapping. |
| `profile.py` | `CompanyProfile` (NAICS, set-aside eligibilities, keywords, states). |
| `scoring.py` | `score_fit()`: five weighted parts, each with a reason. |
| `far_tool.py` | `far_lookup()`: dense retrieval over the FAR with refusal gates. No LLM. |
| `tools.py` | The four tools, with input checks. Shared by MCP and the agent. |
| `mcp_server.py` | MCP server over stdio (official Python SDK v2). |
| `llm.py` | LLM interface: Ollama, plus offline fakes for tests and evals. |
| `agent.py` | Tool-calling loop and go/no-go brief. |
| `evals.py` | Runs `evals/cases.jsonl`. |

## Setup

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/). The FAR tool needs the sibling
abstain-rag checkout at `../abstain-rag` (corpus, cached index, calibrated gate values).

```bash
uv sync                    # installs everything, including abstain-rag from ../abstain-rag
uv sync --no-group far     # without the FAR tool (what CI does)
```

Set `ABSTAIN_RAG_DIR` if abstain-rag lives somewhere else. Set `RFP_DATA_DIR` to move `data/`.

## Get data

Two sources. Use either or both.

```bash
uv run rfp-agent extract           # public daily CSV, no key, ~230 MB
uv run rfp-agent fetch --days 7    # SAM.gov API, needs a key, cached in data/raw/
uv run rfp-agent build             # merge, keep open notices -> data/opportunities.jsonl
```

The API key is read from the macOS Keychain (`security find-generic-password -s sam-gov-api ...`)
or from `SAM_API_KEY`. It is never written to disk. Personal keys have low daily limits, so
`fetch` stops after 3 live calls a day (`--budget` to change) and reuses the cache.

Note: the API's `offset` parameter is a **page index**, not a record offset.

## Use it

```bash
uv run rfp-agent search "data analytics" --naics 5415 --set-aside small_business
uv run rfp-agent score <notice_id> --profile examples/atlanta_it_profile.toml
uv run rfp-agent far "When must a contracting officer set aside an acquisition for small business?"
uv run rfp-agent brief --llm fake --out runs/brief.md       # offline plan, no LLM
uv run rfp-agent brief --llm ollama --model qwen2.5:7b      # real local model
uv run rfp-agent eval                                       # evals with offline baseline
```

### MCP server

```bash
uv run rfp-agent-mcp
```

Claude Desktop / Claude Code config:

```json
{"mcpServers": {"rfp-agent": {"command": "uv", "args": ["--directory", "/path/to/rfp-agent", "run", "rfp-agent-mcp"]}}}
```

Tools: `search_opportunities(query, naics, set_aside, days, limit, min_days_left)`,
`get_opportunity(notice_id)`, `score_opportunity(notice_id, profile_path)`, `far_lookup(question)`.

## Fit score

| Part | Points | Rule |
|---|---|---|
| NAICS | 35 | exact code 35; same 4-digit group 20; none listed 10 |
| Set-aside | 25 | firm holds it 25; open competition 15; firm lacks it 0 and total capped at 10 |
| Keywords | 20 | 2+ in title 20; 1 in title 12; only in description 6 |
| Deadline | 10 | enough days 10; at least half 5 |
| Place | 10 | target state 10; not listed 5; other state 2 |

If neither NAICS nor keywords match, the total is capped at 30. The reasons for each weight are in
`src/rfp_agent/scoring.py`. The brief turns scores into GO (70+), REVIEW (40-69) or NO-GO, and
never says GO for an ineligible notice, an impossible deadline, or a sole-source/special notice.

## FAR refusal

`far_lookup` retrieves 50 FAR passages, collapses them to sections, and checks two gates
calibrated in abstain-rag:

- **floor**: the best section score must be at least 0.711 (set from nonsense probe queries);
- **margin**: the best section must beat the mean of the next nine by at least 0.0086.

If either fails, `answer_allowed` is false. The tool returns evidence only; it never writes an answer.

## Tests and quality

```bash
uv run pytest -q        # no network, no Ollama; FAR tests skip if abstain-rag is missing
uv run ruff check .
```

CI (`.github/workflows/ci.yml`) runs ruff, pytest, and offline evals without the FAR index.

## Learn

`docs/LEARN.md` walks through every step, with commands and check-yourself questions.
