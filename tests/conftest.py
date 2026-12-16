"""Shared fixtures for reel_factory tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from reel_factory.schema import AnalysisResult, BrollIndex, ReelManifest

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def golden_manifest() -> ReelManifest:
    data = json.loads((EXAMPLES / "reel2_golden_manifest.json").read_text(encoding="utf-8"))
    return ReelManifest.model_validate(data)


@pytest.fixture
def sample_analysis() -> AnalysisResult:
    data = json.loads((EXAMPLES / "reel2_sample_analysis.json").read_text(encoding="utf-8"))
    return AnalysisResult.model_validate(data)


@pytest.fixture
def broll_index() -> BrollIndex:
    data = json.loads((EXAMPLES / "reel2_broll_index.json").read_text(encoding="utf-8"))
    return BrollIndex.model_validate(data)