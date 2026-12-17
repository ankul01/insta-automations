"""RF-06 packaging acceptance tests (offline)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import typer.main
from typer.testing import CliRunner

from reel_factory.cli import app

REPO_ROOT = Path(__file__).resolve().parents[1]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _parse_yaml_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    assert match, "missing YAML frontmatter"
    block = match.group(1)
    out: dict[str, str] = {}
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match_line = re.match(r"^([^:]+):\s*(.*)$", stripped)
        if not match_line:
            continue
        key = match_line.group(1).strip()
        value = match_line.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def test_gemini_md_exists_and_nonempty() -> None:
    path = REPO_ROOT / "GEMINI.md"
    assert path.is_file() and path.stat().st_size > 0


def test_gemini_content_invariants() -> None:
    text = _read(REPO_ROOT / "GEMINI.md")
    assert "@aarya.choudhary18" in text
    assert "Broll/index.json" in text
    assert "read-only" in text.lower() or "read only" in text.lower()
    assert "Never search" in text or "never search" in text
    assert "approved" in text and "Export final" in text
    assert "Style/style-guide.md" in text
    assert "make-reel" in text or "SKILL.md" in text
    assert "MASTER_PROMPT.md" in text
    assert "qa_ig_mask.jpg" in text
    assert "validate" in text


def test_creator_mode_rule_exists() -> None:
    path = REPO_ROOT / ".agents/rules/creator-mode.md"
    assert path.is_file() and path.stat().st_size > 0


def test_creator_mode_has_description_and_trigger_frontmatter() -> None:
    fm = _parse_yaml_frontmatter(_read(REPO_ROOT / ".agents/rules/creator-mode.md"))
    assert fm.get("description")
    assert fm.get("trigger") == "always_on"
    assert fm.get("globs") == "**/*"
    assert fm.get("alwaysApply") == "true"


def test_make_reel_skill_frontmatter() -> None:
    path = REPO_ROOT / ".agents/skills/make-reel/SKILL.md"
    assert path.is_file() and path.stat().st_size > 0
    fm = _parse_yaml_frontmatter(_read(path))
    assert fm.get("name") == "make-reel"
    assert fm.get("description")


def test_skill_subcommands_registered_in_cli() -> None:
    skill_body = _read(REPO_ROOT / ".agents/skills/make-reel/SKILL.md")
    tokens = set(re.findall(r"uv run reel ([a-z][a-z0-9-]*)", skill_body))
    assert tokens, "expected uv run reel subcommands in SKILL.md"
    registered = set(typer.main.get_command(app).commands.keys())
    assert tokens <= registered
    expected_minimum = {"analyze", "broll-prep", "validate", "render", "doctor"}
    assert expected_minimum <= tokens


def test_skill_has_full_flag_command_blocks() -> None:
    text = _read(REPO_ROOT / ".agents/skills/make-reel/SKILL.md")
    assert "uv run reel validate \\" in text
    assert "--broll-index Broll/index.json" in text
    assert "uv run reel render --mode preview \\" in text
    assert "uv run reel render --mode final \\" in text
    assert "uv run reel analyze --raw" in text
    assert "uv run reel broll-prep" in text
    assert "No-B-roll variant" in text
    assert "validate \\" in text.split("No-B-roll variant")[1]
    assert "--manifest work/<slug>/reel_manifest.json" in text.split("No-B-roll variant")[1]
    assert "--broll-index" not in text.split("No-B-roll variant")[1].split("```")[1]


def test_skill_content_requirements() -> None:
    text = _read(REPO_ROOT / ".agents/skills/make-reel/SKILL.md")
    assert "@aarya.choudhary18" in text
    assert "split_screen" in text
    assert "narrative_captions" in text
    assert "fullscreen_list" in text
    assert "Raw/<reel-folder>/" in text
    assert "18–28s" in text
    assert "<raw-dir>/concept.txt" in text
    assert "Raw/concept.txt" in text
    assert "omit `--broll-index`" in text or "omit --broll-index" in text
    assert "qa_report.json" in text
    assert "qa_ig_mask.jpg" in text
    assert "exit code `1`" in text or "exit `1`" in text
    assert "approved" in text and "Export final" in text
    assert "Broll/" in text and "never search" in text.lower()


def test_skill_instructs_plain_english_errors_and_debug_gating() -> None:
    text = _read(REPO_ROOT / ".agents/skills/make-reel/SKILL.md")
    assert "plain English" in text
    assert "debug" in text
    assert "show technical details" in text


def test_style_guide_exists() -> None:
    path = REPO_ROOT / "Style/style-guide.md"
    assert path.is_file() and path.stat().st_size > 0
    text = _read(path)
    for token in ("#111114", "#F5F0E6", "#B8292F", "@aarya.choudhary18"):
        assert token in text
    for token in (
        "Talking-Head",
        "Action Montage",
        "Raw/<reel-folder>/",
        "split_screen",
        "narrative_captions",
        "fullscreen_list",
        "rect: null",
        "18–28s",
    ):
        assert token in text


def test_setup_script_exists_executable_bit() -> None:
    path = REPO_ROOT / "scripts/setup_laptop.sh"
    assert path.is_file() and path.stat().st_size > 0
    assert path.stat().st_mode & 0o111


def test_setup_script_bash_n_syntax() -> None:
    path = REPO_ROOT / "scripts/setup_laptop.sh"
    subprocess.run(["bash", "-n", str(path)], check=True)


def test_setup_script_patterns() -> None:
    text = _read(REPO_ROOT / "scripts/setup_laptop.sh")
    assert "command -v ffmpeg" in text
    assert "command -v uv" in text
    assert "uv sync --extra mac || uv sync" in text
    assert "curl -fsSL --proto =https --tlsv1.2 --retry 2 --max-time 120" in text
    assert "FACE_LANDMARKER_URL" in text


def test_how_to_use_line_count_max_15() -> None:
    path = REPO_ROOT / "HOW_TO_USE.md"
    assert path.is_file()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 15


def test_how_to_use_no_uv_or_ffmpeg_tokens() -> None:
    text = _read(REPO_ROOT / "HOW_TO_USE.md").lower()
    assert "uv" not in text
    assert "ffmpeg" not in text
    assert "json" not in text


def test_how_to_use_subfolder_guidance() -> None:
    text = _read(REPO_ROOT / "HOW_TO_USE.md")
    assert "Raw/" in text
    assert "folder" in text.lower() or "subfolder" in text.lower()


def test_golden_manifest_validates_cleanly() -> None:
    manifest = REPO_ROOT / "examples/reel2_golden_manifest.json"
    analysis = REPO_ROOT / "examples/reel2_sample_analysis.json"
    broll = REPO_ROOT / "examples/reel2_broll_index.json"
    for fixture in (manifest, analysis, broll):
        assert fixture.is_file(), f"missing golden fixture: {fixture.name}"

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "validate",
            "--manifest",
            str(manifest),
            "--analysis",
            str(analysis),
            "--broll-index",
            str(broll),
        ],
    )
    assert result.exit_code == 0