# Learn rfp-agent, step by step

This guide explains how the project works. Each section says what a step does, why it is built
that way, the exact commands, and a few questions to check yourself.

Run every command from the repo root.

---

## 1. The data layer

**What it does.** It gets contract notices from SAM.gov and turns them into one clean list.

There are two sources:

- **The SAM.gov Opportunities API.** Needs a free API key. Returns JSON. Fresh.
- **The public CSV extract.** No key. One big file (~230 MB), rebuilt every day.
  URL: `https://falextracts.s3.amazonaws.com/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv`

**Why two sources.** Personal API keys can be limited to about 10 calls a day. The CSV has
everything open right now and costs nothing. The API is good for the newest notices.

**How the API client stays safe.**

- The key comes from the macOS Keychain or the `SAM_API_KEY` env var. It is never saved.
- Error messages are cleaned so the key cannot leak into a log.
- Every response is saved in `data/raw/`. The same request is never sent twice.
- Every live call is logged in `data/raw/calls.log` (without the key).
- After 3 live calls in a day, the client refuses and tells you to use the cache.

**Two surprises we found.**

- The API's `offset` is a **page number**, not a record number. `offset=1, limit=1000` gives
  records 1001-2000. `offset=1000` gives an empty page.
- The CSV is encoded as Windows-1252, not UTF-8. Reading it as UTF-8 crashes on curly quotes.

**Normalizing.** Both sources become the same `Opportunity` dataclass (`models.py`). Set-aside
codes like `SBA`, `8A`, `SDVOSBC` map to plain categories like `small_business`, `8a`, `sdvosb`.
Some codes arrive as `'["SBA"]'`; `clean_code()` fixes that.

**Filtering.** We keep only notices that are active and have a response deadline in the future.

**Removing duplicates.** One opportunity is often posted many times. Each amendment or refresh gets a
new notice id but keeps the solicitation number. `store.dedupe()` treats two notices as the same
opportunity when they have the same notice id, or the same department and solicitation number
(ignoring case, spaces and punctuation). It keeps the newest posted one. Numbers like `N/A` are
never grouped, because they say nothing about identity.

On the store built 2026-11-26 it removed 4,398 of 15,171 notices (29%), leaving 10,773. GSA's
Multiple Award Schedule alone appeared 60 times. `build` dedupes before saving; the tools dedupe
again on load, so an older store file is also cleaned.

**Commands.**

```bash
uv run rfp-agent extract           # download the CSV
uv run rfp-agent fetch --days 7    # API, last 7 days, 1 page of 1000
uv run rfp-agent build             # merge both, keep open ones
head -c 600 data/opportunities.jsonl
```

**Check yourself.**

1. Why does the client save every raw response before doing anything else with it?
2. What would happen if you used `offset=1000` to get the second page?
3. A notice has no response deadline. Is it kept? Why?
4. Where could the API key leak if we were careless, and how does the code stop each one?
5. Why group by department *and* solicitation number, not by solicitation number alone?
6. An agency reuses one solicitation number for two different jobs. What does `dedupe()` do, and is that OK?

---

## 2. The FAR tool

**What it does.** Given a question, it finds FAR sections that may answer it. It also says
whether the FAR really covers the question (`answer_allowed`).

**How.**

1. The FAR is split into 6,003 passages (from the abstain-rag project).
2. Each passage is turned into a vector by the `bge-small-en-v1.5` model. The vectors are cached.
3. The question is turned into a vector too. FAISS finds the 50 closest passages.
4. Passages are collapsed to sections. A section's score is its best passage's score.
5. Two gates decide `answer_allowed`:
   - **Floor.** The top section score must be at least 0.711.
   - **Margin.** The top section must beat the average of the next nine by at least 0.0086.

**Why the floor.** abstain-rag set it from "word salad" probes: random FAR words glued together.
Real FAR questions should score higher than nonsense. The floor is the 95th percentile of the
nonsense scores, lowered if needed so it refuses no more than 10% of known-good questions.

**Why the margin.** A real answer usually has one section that stands out. When many sections
score about the same, the evidence is diffuse and probably off-topic.

**Why no LLM inside.** The tool returns evidence. Whatever writes the answer must cite it. Keeping
the LLM out makes the refusal decision cheap, fast, and testable.

**Commands.**

```bash
uv run rfp-agent far "When must a contracting officer set aside an acquisition for small business?"
uv run rfp-agent far "How do I bake sourdough bread at home?"
```

The first returns `answer_allowed: true` and FAR 19.502-x. The second returns `false`.

**Check yourself.**

1. Why does the tool collapse passages into sections before checking the gates?
2. A question scores top1 = 0.75 and margin = 0.002. What does the tool return, and why?
3. Why use nonsense probes to set the floor instead of a set of labeled "unanswerable" questions?
4. "What is the per diem rate in Atlanta?" scores 0.62. Is refusing right, even though FAR 31.205-46 talks about travel costs?

---

## 3. Fit scoring

**What it does.** It scores one notice against one company, from 0 to 100, with reasons.

**The company profile** is a small TOML file (`examples/atlanta_it_profile.toml`):
NAICS codes, set-aside eligibilities, keywords, target states, and the minimum days needed to write a proposal.

**The five parts.**

| Part | Max | Why it matters |
|---|---|---|
| NAICS | 35 | The agency chose it to describe the work. Strongest signal. |
| Set-aside | 25 | Decides who may bid. A set-aside you hold means fewer rivals. |
| Keywords | 20 | Quick check that the work matches what you do. |
| Deadline | 10 | A good proposal needs time. |
| Place | 10 | Local work is easier to staff, but much IT work is remote. |

**Two caps.**

- Not eligible for the set-aside: total capped at 10. You cannot legally bid.
- No NAICS match and no keyword match: total capped at 30. You could bid, but the work is not yours.

**Small details that matter.**

- Keywords match whole words only. Otherwise "AI" would match "maintenance".
- Some eligibilities imply others. An SDVOSB is also a small business and a VOSB.

**Commands.**

```bash
uv run rfp-agent search "software" --naics 5415 --limit 3
uv run rfp-agent score <notice_id from above>
```

**Check yourself.**

1. A notice is a perfect match but set aside for 8(a). The firm is only a small business. What is the score?
2. Why does a keyword in the title earn more than the same keyword in the description?
3. Why is the NAICS weight the largest?
4. Change the profile's `states` to `[]`. Which part of the score changes, and how?

---

## 4. The MCP server

**What it does.** It exposes four tools over the Model Context Protocol, so any MCP client can call them.

- `search_opportunities(query, naics, set_aside, days, limit, min_days_left)`
- `get_opportunity(notice_id)`
- `score_opportunity(notice_id, profile_path)`
- `far_lookup(question)`

**How.** `tools.py` has the real functions. `mcp_server.py` wraps them with the official Python
SDK. In SDK version 2, `FastMCP` was renamed `MCPServer`.

**Why a separate `tools.py`.** The MCP server and the agent loop share the same code. Tests call
the functions directly, with no protocol in the way.

**Safety at the boundary.** Inputs may come from an LLM, so `tools.py` checks them:

- `notice_id` must be letters, digits, `-` or `_`.
- `profile_path` must be a `.toml` file inside the project (or `RFP_PROFILE_DIR`). `../../etc/passwd` is refused.
- Errors come back as `{"error": ...}` instead of crashing, so the model can try again.

**Commands.**

```bash
uv run rfp-agent-mcp            # starts and waits on stdin; Ctrl-C to stop
uv run pytest tests/test_mcp_server.py -q
```

**Check yourself.**

1. Why do tool errors come back as data instead of exceptions?
2. What stops a model from reading any file on the machine through `profile_path`?
3. How does the in-process test talk to the server without starting a subprocess?

---

## 5. The agent loop

**What it does.** It gives an LLM the tools and lets it work: search, score, look up the FAR,
then write a summary. Then it builds a go/no-go brief.

**The loop** (`agent.py`, `run_loop`):

1. Send the messages and the tool list to the LLM.
2. If the LLM asks for tools, run them and add the results to the messages.
3. If it answers in plain text, stop. Also stop after `max_steps`.

**The LLM is pluggable** (`llm.py`). Anything with a `chat(messages, tools)` method works:

- `OllamaLLM`: a local model through Ollama.
- `ScriptedLLM`: replays fixed replies. For tests.
- `RouterLLM`: keyword rules that pick one tool. An offline baseline for evals.
- `BriefPolicyLLM`: a fixed plan for the brief. Lets you run the brief with no model.

**Why the brief tables come from the trace.** Every tool call is recorded. The opportunity table
and FAR list are built from those records, not from the model's text. So every notice id and FAR
section in the brief came from a real tool result. The model cannot make one up.

**How the brief picks notices.** It searches all open notices with at least the profile's
`min_days_to_deadline` left, ranked by fit score (`search_opportunities` with `profile_path`).
The deadline only breaks ties. An earlier version took the first 5 notices by deadline, so a weak
notice due tomorrow beat a perfect one due next month.

**Why the decision is rule-based.** GO / REVIEW / NO-GO comes from the score, eligibility,
deadline, and notice type. The model writes the summary but cannot flip a decision.

**Tool results are trimmed** to 3,000 characters, but always as valid JSON (list items are
dropped first). Cutting JSON in the middle breaks the model's input.

**Commands.**

```bash
uv run rfp-agent brief --llm fake --out runs/brief.md
uv run rfp-agent brief --llm ollama --model qwen2.5:7b --out runs/brief_qwen.md
```

**What real models did** (2026-11-27, same profile):

- qwen2.5:7b searched with every filter at once and got nothing. When the empty result started
  saying why, it retried with fewer filters, scored 1 of 6 notices, and looked up the FAR. Its summary
  got the NAICS code wrong. Output: `examples/brief_qwen2.5_7b.md`.
- llama3.1:8b put all eleven keywords into one query, got nothing, and stopped. In an earlier run it
  made up three notice ids in its summary. The tables stayed empty, because they come from the trace.

**Check yourself.**

1. Why build the brief's tables from the trace instead of asking the model to write them?
2. What happens if the model keeps calling tools forever?
3. A notice scores 78 but is a "Special Notice". What decision does the brief show, and why?
4. How would you add a new LLM provider?
5. Why does an empty search result now include a hint? What did models do without it?

---

## 6. Evals

**What it does.** `evals/cases.jsonl` holds 19 cases of three kinds:

- **tool_choice**: a prompt and the tool the model should pick first.
- **refusal**: a question and whether the FAR tool should allow an answer.
- **fit**: a made-up notice and the score band it should land in.

Cases with `"hand_review": true` are judgment calls. Read the `note` and decide if you agree.

**Commands.**

```bash
uv run rfp-agent eval                    # RouterLLM baseline + real FAR index
uv run rfp-agent eval --no-far           # skip FAR cases (what CI does)
uv run rfp-agent eval --llm ollama --model llama3.1:8b
```

Results print to the screen and save to `runs/evals.json`. Tool-choice lines also show the model's
arguments, but only the tool name is graded.

**Real numbers** (2026-11-27, Ollama, temperature 0, real FAR index):

| Category | Cases | RouterLLM | llama3.1:8b | qwen2.5:7b |
|---|---|---|---|---|
| Tool choice | 7 | 7/7 | 7/7 | 7/7 |
| FAR refusal | 7 | 7/7 | 7/7 | 7/7 |
| Fit bands | 5 | 5/5 | 5/5 | 5/5 |

Only the tool-choice row uses the model; refusal and fit are the same for every model. Both models
passed every tool-choice case but made argument mistakes the evals do not grade (an invented
`profile_path`, extra filters nobody asked for). And both did much worse on the full brief task
(section 5). The evals are too small and too easy to tell these models apart.

**Be honest about what passes mean.** The RouterLLM rules and the tool-choice cases were written
together, so the baseline passing proves the plumbing works, not that routing is solved. The
refusal cases were checked against the index while building. Add new cases you have not tried
yet to get a fair number.

**Check yourself.**

1. Why is a 100% score for RouterLLM on tool choice not impressive? Why is 7/7 for llama3.1:8b not much better?
2. What would a good "held-out" refusal case look like?
3. Why test fit with score bands instead of exact scores?

---

## 7. Tests and CI

**What it does.** `uv run pytest -q` runs every test with no network and no Ollama.

- HTTP is faked with `httpx.MockTransport`.
- The LLM is faked with `ScriptedLLM` / `RouterLLM`.
- FAR tests use a fake search function. They need the `abstain_rag` package for its gate math,
  so they skip when it is not installed. One smoke test uses the real index and skips without it.
- `conftest.py` points `RFP_DATA_DIR` at a temp folder and sets a fake key, so tests never touch real data.

**CI** (`.github/workflows/ci.yml`) runs `uv sync --frozen --no-group far`, then ruff, pytest,
and the offline evals. abstain-rag is a local path dependency, so CI leaves that group out.

**Commands.**

```bash
uv run pytest -q
uv run ruff check .
```

**Check yourself.**

1. How do the tests make sure a real API key never gets used?
2. Why does CI pass `--frozen`?
3. Which tests skip in CI, and what would you need to run them there?
