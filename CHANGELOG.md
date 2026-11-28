# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-11-28

First release.

### Added

- **Data:** load open notices from SAM.gov's public daily extract (no key) and the SAM.gov API (key from the
  macOS Keychain or `SAM_API_KEY`, every response cached, daily call budget).
- **Duplicate removal:** notices that share a notice id, or a department and solicitation number, count as one
  opportunity; the newest posting is kept (15,171 → 10,773 on the 2026-11-26 store).
- **Fit score:** rule-based 0-100 score for a company profile (NAICS, set-aside, keywords, deadline, place),
  each part with a written reason; GO / REVIEW / NO-GO bands.
- **FAR lookup:** dense retrieval over the FAR with a calibrated score floor (0.711) and margin gate; refuses
  when the FAR does not cover a question and never writes an answer itself.
- **Search:** whole-word matching, phrase-first matching for multi-word queries, ranking by fit when a profile
  is given, and a hint when nothing matches.
- **MCP server** with four tools: `search_opportunities`, `get_opportunity`, `score_opportunity`, `far_lookup`.
- **Agent:** tool-calling loop with local models through Ollama that writes a go/no-go brief; tables are built
  only from tool results.
- **Evals:** 19 cases (tool choice, FAR refusal, fit bands), run offline and with real local models; 4
  judgment-call cases reviewed by a person.
- **Command line:** `extract`, `fetch`, `build`, `search`, `score`, `far`, `brief`, `eval`.
- **Project page** on GitHub Pages with a six-step walkthrough, light and dark mode.
- 78 tests, ruff, and CI (lint, tests, offline evals).

[1.0.0]: https://github.com/gss-18/rfp-agent/releases/tag/v1.0.0
