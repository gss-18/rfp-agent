import json

import numpy as np
import pytest

from rfp_agent import far_tool
from rfp_agent.far_tool import FarTool, FarUnavailable, GateConfig, load_corpus, load_gate_config

CORPUS = {
    "52.212-4#0": {"title": "FAR 52.212-4 Contract Terms and Conditions", "text": "Commercial terms...", "section": ""},
    "52.212-4#1": {"title": "FAR 52.212-4 Contract Terms and Conditions", "text": "More terms", "section": ""},
    **{f"1.{i:03d}#0": {"title": f"FAR 1.{i:03d}", "text": "filler", "section": ""} for i in range(20)},
}
GATES = GateConfig(floor=0.71, margin_m=0.0086)


def fake_search(top: float, rest: float):
    """Best passage scores `top`, its sibling passage a bit lower, then flat `rest` for other sections."""
    ids = ["52.212-4#0", "52.212-4#1"] + [f"1.{i:03d}#0" for i in range(20)]
    scores = np.array([top, top - 0.01] + [rest] * 20, dtype=np.float32)

    def search(question, k):
        return scores[:k], ids[:k]

    return search


def test_gate_config_and_corpus_from_files(tmp_path):
    (tmp_path / "runs/cp3").mkdir(parents=True)
    (tmp_path / "runs/cp3/results.json").write_text(json.dumps({"far": {"params": {"floor": 0.7, "margin_m": 0.01}}}))
    (tmp_path / "data/far").mkdir(parents=True)
    (tmp_path / "data/far/corpus.jsonl").write_text(json.dumps({"_id": "1.1#0", "title": "T", "text": "x"}) + "\n")
    assert load_gate_config(tmp_path) == GateConfig(0.7, 0.01)
    assert load_corpus(tmp_path)["1.1#0"]["section"] == "1.1"


def test_missing_files_raise_unavailable(tmp_path):
    with pytest.raises(FarUnavailable):
        load_gate_config(tmp_path)
    with pytest.raises(FarUnavailable):
        load_corpus(tmp_path)
    with pytest.raises(FarUnavailable):
        FarTool.from_abstain_rag(tmp_path)


@pytest.fixture
def needs_abstain_rag():
    pytest.importorskip("abstain_rag.gates", reason="abstain-rag not installed")


def test_answer_allowed_when_clear_winner(needs_abstain_rag):
    r = FarTool(fake_search(0.85, 0.70), CORPUS, GATES).lookup("which clause covers commercial terms?")
    assert r["answer_allowed"] is True
    assert r["sections"][0]["section"] == "52.212-4"
    assert r["sections"][0]["title"].startswith("FAR 52.212-4")
    # passages are not collapsed: both 52.212-4 passages appear
    assert [p["id"] for p in r["passages"][:2]] == ["52.212-4#0", "52.212-4#1"]
    assert r["scores"]["floor"] == 0.71


def test_refuses_below_floor(needs_abstain_rag):
    r = FarTool(fake_search(0.50, 0.40), CORPUS, GATES).lookup("how do I bake bread?")
    assert r["answer_allowed"] is False and "floor" in r["reason"]


def test_refuses_when_margin_too_small(needs_abstain_rag):
    r = FarTool(fake_search(0.80, 0.799), CORPUS, GATES).lookup("vague question")
    assert r["answer_allowed"] is False and "margin" in r["reason"]


def test_empty_question_rejected(needs_abstain_rag):
    with pytest.raises(ValueError):
        FarTool(fake_search(0.8, 0.7), CORPUS, GATES).lookup("  ")


def test_real_index_smoke():
    """Runs only on a machine with the abstain-rag index (not in CI)."""
    root = far_tool.abstain_rag_dir()
    if not (root / "data/index/far/embeddings.npy").exists():
        pytest.skip("abstain-rag FAR index not present")
    pytest.importorskip("abstain_rag.retrieval")
    tool = FarTool.from_abstain_rag(root)
    yes = tool.lookup("When must a contracting officer set aside an acquisition for small business?")
    no = tool.lookup("How do I bake sourdough bread at home?")
    assert yes["answer_allowed"] and yes["sections"][0]["section"].startswith("19.")
    assert not no["answer_allowed"]
