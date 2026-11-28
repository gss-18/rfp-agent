"""Command line: uv run rfp-agent <command> ...  (run with --help to see commands)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rfp_agent import store
from rfp_agent.config import raw_dir


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_fetch(a: argparse.Namespace) -> None:
    from rfp_agent.sam_client import SamClient

    client = SamClient(daily_budget=a.budget)
    rows = client.fetch_recent(days=a.days, max_pages=a.pages, allow_live=not a.cache_only)
    print(f"{len(rows)} rows (live calls today: {client.calls_today()}/{a.budget})")


def cmd_extract(a: argparse.Namespace) -> None:
    path = store.download_extract()
    print(f"saved {path} ({path.stat().st_size / 1e6:.0f} MB)")


def cmd_build(a: argparse.Namespace) -> None:
    from rfp_agent.sam_client import load_cached_pages

    extract = raw_dir() / store.EXTRACT_FILE
    counts = store.build_store(load_cached_pages(), extract if extract.exists() and not a.api_only else None)
    _print(counts)


def _toolbox():
    from rfp_agent.tools import Toolbox

    return Toolbox()


def cmd_search(a: argparse.Namespace) -> None:
    _print(_toolbox().search_opportunities(a.query, a.naics, a.set_aside, a.days, a.limit,
                                           a.min_days_left, a.profile))


def cmd_score(a: argparse.Namespace) -> None:
    _print(_toolbox().score_opportunity(a.notice_id, a.profile))


def cmd_far(a: argparse.Namespace) -> None:
    _print(_toolbox().far_lookup(a.question))


def make_llm(name: str, model: str):
    from rfp_agent.llm import BriefPolicyLLM, OllamaLLM

    return OllamaLLM(model=model) if name == "ollama" else BriefPolicyLLM()


def cmd_brief(a: argparse.Namespace) -> None:
    from rfp_agent.agent import run_brief

    md, _ = run_brief(a.profile, make_llm(a.llm, a.model), _toolbox(), max_steps=a.max_steps)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(md)
        print(f"wrote {a.out}")
    else:
        print(md)


def cmd_eval(a: argparse.Namespace) -> None:
    from rfp_agent.evals import main as eval_main

    sys.exit(eval_main(["--llm", a.llm, "--model", a.model] + (["--no-far"] if a.no_far else [])))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="rfp-agent")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("fetch", help="fetch recent notices from the SAM.gov API (uses your key, cached)")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--pages", type=int, default=1)
    s.add_argument("--budget", type=int, default=3, help="max live API calls per day")
    s.add_argument("--cache-only", action="store_true")
    s.set_defaults(fn=cmd_fetch)

    s = sub.add_parser("extract", help="download the public CSV extract (no key, ~230 MB)")
    s.set_defaults(fn=cmd_extract)

    s = sub.add_parser("build", help="normalize cached data into data/opportunities.jsonl")
    s.add_argument("--api-only", action="store_true")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("search", help="search the local store")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--naics", default="")
    s.add_argument("--set-aside", default="")
    s.add_argument("--days", type=int, default=0)
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--min-days-left", type=int, default=0)
    s.add_argument("--profile", default="", help="rank results by fit score for this profile (.toml)")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("score", help="score one notice against a profile")
    s.add_argument("notice_id")
    s.add_argument("--profile", default="examples/atlanta_it_profile.toml")
    s.set_defaults(fn=cmd_score)

    s = sub.add_parser("far", help="FAR lookup with refusal")
    s.add_argument("question")
    s.set_defaults(fn=cmd_far)

    s = sub.add_parser("brief", help="run the agent and write a go/no-go brief")
    s.add_argument("--profile", default="examples/atlanta_it_profile.toml")
    s.add_argument("--llm", choices=["fake", "ollama"], default="fake")
    s.add_argument("--model", default="qwen2.5:7b")
    s.add_argument("--max-steps", type=int, default=12)
    s.add_argument("--out", default="")
    s.set_defaults(fn=cmd_brief)

    s = sub.add_parser("eval", help="run evals/cases.jsonl")
    s.add_argument("--llm", choices=["fake", "ollama"], default="fake")
    s.add_argument("--model", default="qwen2.5:7b")
    s.add_argument("--no-far", action="store_true", help="skip cases that need the FAR index")
    s.set_defaults(fn=cmd_eval)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
