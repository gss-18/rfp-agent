"""FAR lookup tool: retrieve FAR passages for a question and decide whether the FAR covers it.

It uses abstain-rag's dense retriever (bge-small + FAISS) and its gate helpers. There is no LLM
here. The tool returns evidence plus `answer_allowed`:

- top section score must reach the calibrated floor (set in abstain-rag from nonsense probes), and
- the margin (top score minus the mean of the next 9 sections) must reach the tuned threshold.

If either fails, answer_allowed is False and a caller should refuse instead of answering.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from rfp_agent.config import abstain_rag_dir

SearchFn = Callable[[str, int], tuple[np.ndarray, list[str]]]  # question, k -> (scores, passage ids)
K_PASSAGES = 50  # same k abstain-rag used when it calibrated the gates
TOP_SECTIONS = 5
TOP_PASSAGES = 5
PASSAGE_CHARS = 700


class FarUnavailable(RuntimeError):
    """The FAR corpus/index or the abstain-rag package is not available."""


@dataclass(frozen=True)
class GateConfig:
    floor: float
    margin_m: float


def load_gate_config(root: Path | None = None) -> GateConfig:
    root = root or abstain_rag_dir()
    path = root / "runs" / "cp3" / "results.json"
    if not path.exists():
        raise FarUnavailable(f"gate params not found: {path}")
    params = json.loads(path.read_text())["far"]["params"]
    return GateConfig(floor=float(params["floor"]), margin_m=float(params["margin_m"]))


def load_corpus(root: Path | None = None) -> dict[str, dict[str, str]]:
    """FAR passages keyed by id like '52.212-4#0' -> {title, text, section}."""
    root = root or abstain_rag_dir()
    path = root / "data" / "far" / "corpus.jsonl"
    if not path.exists():
        raise FarUnavailable(f"FAR corpus not found: {path}")
    out: dict[str, dict[str, str]] = {}
    with path.open() as f:
        for line in f:
            d = json.loads(line)
            out[d["_id"]] = {"title": d.get("title", ""), "text": d.get("text", ""),
                             "section": d.get("section") or d["_id"].split("#")[0]}
    return out


def _gates():
    try:
        from abstain_rag.gates import section_scores, signals
    except ImportError as e:  # CI installs without abstain-rag
        raise FarUnavailable("abstain-rag is not installed (uv sync --group far)") from e
    return section_scores, signals


class _NoVocab:
    """signals() wants a vocabulary for its third signal. The FAR gate does not use it."""

    def coverage(self, query: str) -> float:
        return 0.0


class FarTool:
    def __init__(self, search: SearchFn, corpus: dict[str, dict[str, str]], gates: GateConfig) -> None:
        self.search = search
        self.corpus = corpus
        self.gates = gates

    @classmethod
    def from_abstain_rag(cls, root: Path | None = None) -> FarTool:
        """Load the corpus, the cached embeddings, and the calibrated gate params from abstain-rag."""
        root = root or abstain_rag_dir()
        corpus = load_corpus(root)
        gates = load_gate_config(root)
        cache = root / "data" / "index" / "far"
        if not (cache / "embeddings.npy").exists():
            raise FarUnavailable(f"FAR index not found: {cache}")
        try:
            from abstain_rag.beir import doc_text
            from abstain_rag.retrieval import DenseRetriever
        except ImportError as e:
            raise FarUnavailable("abstain-rag is not installed (uv sync --group far)") from e
        retriever = DenseRetriever()
        ids = list(corpus)
        retriever.build(ids, [doc_text(corpus[i]) for i in ids], cache_dir=cache)

        def search(question: str, k: int) -> tuple[np.ndarray, list[str]]:
            scores, ranked = retriever.search([question], k=k)
            return scores[0], ranked[0]

        return cls(search, corpus, gates)

    def lookup(self, question: str) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise ValueError("question is empty")
        section_scores, signals = _gates()
        scores, ids = self.search(question, K_PASSAGES)
        sec_scores = section_scores(np.asarray(scores), ids)
        sec_ids = list(dict.fromkeys(pid.split("#")[0] for pid in ids))
        if len(sec_scores) < 2:
            raise ValueError("retriever returned fewer than 2 sections; cannot compute the margin")
        sig = signals(sec_scores, question, _NoVocab())
        top1, margin = sig["top1"], sig["margin"]
        floor_ok = top1 >= self.gates.floor
        margin_ok = margin >= self.gates.margin_m
        sections = []
        for sec, score in list(zip(sec_ids, sec_scores, strict=False))[:TOP_SECTIONS]:
            first = self.corpus.get(f"{sec}#0") or {}
            title = first.get("title", f"FAR {sec}")
            sections.append({"section": sec, "title": title, "score": round(float(score), 4)})
        passages = []
        for pid, score in list(zip(ids, scores, strict=False))[:TOP_PASSAGES]:
            p = self.corpus.get(pid, {})
            passages.append({"id": pid, "section": pid.split("#")[0], "title": p.get("title", ""),
                             "text": p.get("text", "")[:PASSAGE_CHARS], "score": round(float(score), 4)})
        if not floor_ok:
            reason = "top section score is below the calibrated floor: the FAR likely does not cover this"
        elif not margin_ok:
            reason = "no section stands out from the rest (margin gate failed): evidence is too diffuse"
        else:
            reason = "passed floor and margin gates"
        return {
            "question": question,
            "answer_allowed": bool(floor_ok and margin_ok),
            "reason": reason,
            "sections": sections,
            "passages": passages,
            "scores": {"top1": round(top1, 4), "margin": round(margin, 4),
                       "floor": self.gates.floor, "margin_threshold": self.gates.margin_m},
        }


_DEFAULT: FarTool | None = None


def far_lookup(question: str) -> dict[str, Any]:
    """Module-level entry point. Loads the abstain-rag index once, on first use."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = FarTool.from_abstain_rag()
    return _DEFAULT.lookup(question)
