"""Paths and settings. Every path can be overridden with an environment variable."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
USER_AGENT = "rfp-agent/0.1"


def data_dir() -> Path:
    """Where raw downloads and the normalized store live (RFP_DATA_DIR, default <repo>/data)."""
    return Path(os.environ.get("RFP_DATA_DIR", REPO_ROOT / "data"))


def raw_dir() -> Path:
    return data_dir() / "raw"


def store_path() -> Path:
    """The normalized opportunity store (one JSON object per line)."""
    return data_dir() / "opportunities.jsonl"


def abstain_rag_dir() -> Path:
    """Root of the abstain-rag checkout that holds the FAR corpus and index (ABSTAIN_RAG_DIR)."""
    return Path(os.environ.get("ABSTAIN_RAG_DIR", REPO_ROOT.parent / "abstain-rag"))
