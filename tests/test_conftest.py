"""Offline unit tests for tests/conftest.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

CONFTEST_PATH = Path(__file__).resolve().parent / "conftest.py"


def _load_conftest():
    spec = importlib.util.spec_from_file_location("tests_conftest", CONFTEST_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("missing_tool", ["ffmpeg", "ffprobe"])
def test_pytest_configure_raises_when_media_tool_missing(
    monkeypatch: pytest.MonkeyPatch,
    missing_tool: str,
) -> None:
    tests_conftest = _load_conftest()

    def fake_which(name: str) -> str | None:
        return None if name == missing_tool else f"/usr/bin/{name}"

    mock_run = MagicMock()
    monkeypatch.setattr(tests_conftest.shutil, "which", fake_which)
    monkeypatch.setattr(tests_conftest.subprocess, "run", mock_run)

    with pytest.raises(RuntimeError, match="ffmpeg and ffprobe must be on PATH"):
        tests_conftest.pytest_configure(MagicMock())

    mock_run.assert_not_called()


def test_conftest_has_no_apt_get_or_sudo() -> None:
    source = CONFTEST_PATH.read_text(encoding="utf-8")
    assert "apt-get" not in source
    assert "sudo" not in source
