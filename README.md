# rfp-agent

An agent that helps a small company find US federal contracts worth bidding on.

It does three things:

1. **Finds opportunities.** It pulls contract notices from SAM.gov, keeps the ones still open, and
   drops repeats of the same opportunity.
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
| `store.py` | Loads the public CSV extract, merges with API data, keeps open notices, removes duplicates, saves jsonl. |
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

### Duplicates

The same opportunity is often posted many times: every amendment or refresh gets a new notice id
but keeps the solicitation number. Two notices count as the same opportunity when they share a
notice id, or the same department and solicitation number (case, spaces and punctuation ignored).
The newest posted version is kept. Placeholder numbers like `N/A` are never grouped.

On the current store (built 2026-11-26) this removes **4,398 of 15,171** notices, leaving 10,773.
None were repeats of the same notice id; all were repeats of a solicitation number. The biggest
group is GSA's Multiple Award Schedule (60 copies). `build` removes them before saving, and the
tools remove them again when loading an older store file.

Known limit: in 273 of the 2,057 groups the titles differ. Almost all are amendments ("Amendment 1",
"Pre-Solicitation" then "Solicitation"), but an agency that reuses one number for different work
would lose all but the newest notice.

## Use it

```bash
uv run rfp-agent search "data analytics" --naics 5415 --set-aside small_business
uv run rfp-agent search --profile examples/atlanta_it_profile.toml --min-days-left 10   # best fit first
uv run rfp-agent score <notice_id> --profile examples/atlanta_it_profile.toml
uv run rfp-agent far "When must a contracting officer set aside an acquisition for small business?"
uv run rfp-agent brief --llm fake --out runs/brief.md       # offline plan, no LLM
uv run rfp-agent brief --llm ollama --model qwen2.5:7b      # real local model
uv run rfp-agent eval                                       # evals with offline baseline
uv run rfp-agent eval --llm ollama --model llama3.1:8b      # evals with a real local model
```

### MCP server

```bash
uv run rfp-agent-mcp
```

Claude Desktop / Claude Code config:

```json
{"mcpServers": {"rfp-agent": {"command": "uv", "args": ["--directory", "/path/to/rfp-agent", "run", "rfp-agent-mcp"]}}}
```

Tools: `search_opportunities(query, naics, set_aside, days, limit, min_days_left, profile_path)`,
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

The brief picks notices by fit: it searches all open notices with at least the profile's
`min_days_to_deadline` left, ranked by fit score. The deadline only breaks ties. (Before this fix it
took the first 5 notices by deadline.)

## FAR refusal

`far_lookup` retrieves 50 FAR passages, collapses them to sections, and checks two gates
calibrated in abstain-rag:

- **floor**: the best section score must be at least 0.711 (set from nonsense probe queries);
- **margin**: the best section must beat the mean of the next nine by at least 0.0086.

If either fails, `answer_allowed` is false. The tool returns evidence only; it never writes an answer.

## Results with a real local model

Measured 2026-11-27 on a Mac through Ollama (temperature 0), with the real FAR index.

| Category | Cases | RouterLLM (rules) | llama3.1:8b | qwen2.5:7b |
|---|---|---|---|---|
| Tool choice | 7 | 7/7 | 7/7 | 7/7 |
| FAR refusal | 7 | 7/7 | 7/7 | 7/7 |
| Fit bands | 5 | 5/5 | 5/5 | 5/5 |

Read this table with care:

- **Only tool choice uses the model.** Refusal is decided by the FAR tool's gates, and fit by the
  rule-based score. Those rows are the same for every model.
- **7 tool-choice cases is very few, and they are easy.** Each names its topic plainly.
- **Only the tool name is graded, not the arguments.** Both models made argument mistakes that
  still passed: in tc-06 both invented a `profile_path` (`"company profile .toml"`,
  `"path/to/company/profile.toml"`; the case gives no path, so any value is a guess), and llama3.1:8b added `set_aside: "none"` to tc-03 and a guessed
  NAICS code to tc-04, which narrow the search in ways the user did not ask for.
- 4 cases are judgment calls (`hand_review`: tc-07, rf-06, rf-07, fit-04). A person reviewed and agreed with
  all 4 expected answers (`human_reviewed` in `evals/cases.jsonl`).

**The full brief task is harder than the evals.** Same models, same profile:

- **qwen2.5:7b** first searched with every filter at once and got 0 results. After the tool started
  explaining empty results, it retried with fewer filters, got 6 notices, scored 1 of them (75, GO),
  and made a FAR lookup. Its summary has a factual error (wrong NAICS code). See
  `examples/brief_qwen2.5_7b.md`.
- **llama3.1:8b** put all eleven profile keywords into one query (every word must match), got 0
  results, and stopped. In the run before the empty-result hint, it also **invented three notice ids**
  in its summary. The brief's tables stayed empty, because they are built only from tool results.

So: the tables in a brief can be trusted to come from real tool results; the model-written summary
cannot. Check it against the tables.

## Tests and quality

```bash
uv run pytest -q        # no network, no Ollama; FAR tests skip if abstain-rag is missing
uv run ruff check .
```

CI (`.github/workflows/ci.yml`) runs ruff, pytest, and offline evals without the FAR index.

## Learn

`docs/LEARN.md` walks through every step, with commands and check-yourself questions.
