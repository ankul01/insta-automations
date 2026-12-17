"""Reel factory: ReelManifest v3.0 schema and validation."""

from reel_factory.qa import QA_STRIP_LABELS, QaReport, generate_qa_artifacts

__version__ = "0.1.0"
__all__ = [
    "QA_STRIP_LABELS",
    "QaReport",
    "__version__",
    "generate_qa_artifacts",
]