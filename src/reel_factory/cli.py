"""Typer CLI entrypoints for reel doctor and validate."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from reel_factory.analyze import analyze_reel
from reel_factory.broll_prep import prepare_broll_sheets
from reel_factory.media_prep import MediaPrepError, normalize_to_proxy, probe_media
from reel_factory.qa import QaRuntimeError, QaViolation, generate_qa_artifacts
from reel_factory.render import RenderError, render_reel
from reel_factory.schema import AnalysisResult, BrollIndex, ReelManifest
from reel_factory.validator import ValidationIssue, validate_manifest

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
console = Console()


_REQUIRED_DIRS = (
    "Raw",
    "Broll",
    "Style",
    "Export",
    "assets/sfx",
    "assets/fonts",
)


@app.command()
def doctor() -> None:
    """Check local toolchain and workspace layout."""
    ok = True
    py_version = platform.python_version()
    console.print(f"Python: {py_version}")
    if not py_version.startswith("3.12."):
        console.print("[red]Python 3.12.x required[/red]")
        ok = False

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    console.print(f"ffmpeg: {ffmpeg or 'missing'}")
    console.print(f"ffprobe: {ffprobe or 'missing'}")
    if not ffmpeg or not ffprobe:
        ok = False

    if ffmpeg:
        try:
            proc = subprocess.run(
                [ffmpeg, "-filters"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if "drawtext" not in (proc.stdout or ""):
                console.print("[yellow]drawtext filter not found (informational)[/yellow]")
        except (OSError, subprocess.TimeoutExpired):
            console.print("[yellow]could not verify drawtext filter[/yellow]")

    for rel in _REQUIRED_DIRS:
        path = Path.cwd() / rel
        if path.is_dir():
            console.print(f"[green]found[/green] {rel}/")
        else:
            console.print(f"[red]missing[/red] {rel}/")
            ok = False

    raise typer.Exit(code=0 if ok else 1)


def _load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _print_issues(issues: list[ValidationIssue]) -> None:
    table = Table(title="Validation issues")
    table.add_column("Code")
    table.add_column("Severity")
    table.add_column("Field")
    table.add_column("Message")
    for issue in issues:
        table.add_row(issue.code, issue.severity, issue.field or "", issue.message)
    console.print(table)


@app.command()
def validate(
    manifest: Annotated[Path, typer.Option("--manifest", exists=True, readable=True)],
    analysis: Annotated[Path, typer.Option("--analysis", exists=True, readable=True)],
    broll_index: Annotated[
        Path | None,
        typer.Option("--broll-index", exists=True, readable=True),
    ] = None,
) -> None:
    """Validate a ReelManifest against analysis and optional b-roll index."""
    try:
        manifest_model = ReelManifest.model_validate(_load_json(manifest))
        analysis_model = AnalysisResult.model_validate(_load_json(analysis))
        index_model = (
            BrollIndex.model_validate(_load_json(broll_index)) if broll_index else None
        )
    except ValidationError as exc:
        console.print("[red]Parse error[/red]")
        console.print(str(exc))
        raise typer.Exit(code=1) from exc
    except json.JSONDecodeError as exc:
        console.print(f"[red]Invalid JSON: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    issues = validate_manifest(manifest_model, analysis_model, index_model)
    if issues:
        _print_issues(issues)
    else:
        console.print("[green]No validation issues[/green]")

    has_errors = any(i.severity == "error" for i in issues)
    raise typer.Exit(code=1 if has_errors else 0)


_PREP_EXTENSIONS = {".mp4", ".mov", ".m4v"}


def _collect_prep_inputs(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    if not input_path.is_dir():
        return []
    files: list[Path] = []
    for child in sorted(input_path.iterdir()):
        if child.is_file() and child.suffix.lower() in _PREP_EXTENSIONS:
            files.append(child)
        elif child.is_file():
            console.print(f"[yellow]skipping unsupported file[/yellow] {child.name}")
    return files


@app.command()
def prep(
    input_path: Annotated[Path, typer.Option("--input", exists=True, readable=True)],
    cache_dir: Annotated[
        Path,
        typer.Option("--cache-dir", writable=True, resolve_path=True),
    ] = Path(".cache/proxies"),
    target_short_edge: Annotated[
        int | None,
        typer.Option("--target-short-edge", min=1),
    ] = None,
) -> None:
    """Normalize source media into cached BT.709 proxies."""
    sources = _collect_prep_inputs(input_path)
    if not sources:
        console.print("[red]no media inputs found[/red]")
        raise typer.Exit(code=1)

    table = Table(title="Proxy prep")
    table.add_column("Source")
    table.add_column("WxH")
    table.add_column("FPS")
    table.add_column("HDR")
    table.add_column("Proxy")

    successes = 0
    for src in sources:
        try:
            info = probe_media(src)
            proxy = normalize_to_proxy(
                src,
                cache_dir,
                target_short_edge=target_short_edge,
            )
            table.add_row(
                src.name,
                f"{info.width}×{info.height}",
                f"{info.fps:.2f}" if info.fps else "—",
                "yes" if info.is_hdr else "no",
                str(proxy),
            )
            successes += 1
        except MediaPrepError as exc:
            console.print(f"[red]failed[/red] {src.name}: {exc}")

    console.print(table)
    raise typer.Exit(code=0 if successes else 1)


def _require_ffmpeg_tools() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        console.print("[red]ffmpeg and ffprobe must be on PATH[/red]")
        raise typer.Exit(code=1)


@app.command()
def analyze(
    raw: Annotated[Path, typer.Option("--raw", exists=True, file_okay=False, dir_okay=True)],
    reel_id: Annotated[str, typer.Option("--reel-id")],
    force: Annotated[bool, typer.Option("--force")] = False,
    work_dir: Annotated[
        Path,
        typer.Option("--work-dir", writable=True, resolve_path=True),
    ] = Path("work"),
) -> None:
    """Analyze raw media into work/<reel_id>/analysis.json."""
    _require_ffmpeg_tools()
    try:
        result = analyze_reel(raw, reel_id, work_dir=work_dir, force=force)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    analysis_path = work_dir / reel_id / "analysis.json"
    console.print(str(analysis_path))
    _ = result
    raise typer.Exit(code=0)


@app.command("broll-prep")
def broll_prep(
    broll_dir: Annotated[
        Path,
        typer.Option("--broll-dir", exists=True, file_okay=False, dir_okay=True),
    ] = Path("Broll"),
    index: Annotated[Path, typer.Option("--index")] = Path("Broll/index.json"),
) -> None:
    """Generate contact sheets for b-roll clips not yet in the index."""
    _require_ffmpeg_tools()
    prepare_broll_sheets(broll_dir=broll_dir, index_path=index)
    raise typer.Exit(code=0)


def _print_qa_violations(violations: list[QaViolation]) -> None:
    if not violations:
        return
    table = Table(title="QA violations")
    table.add_column("Code")
    table.add_column("Severity")
    table.add_column("Message")
    for v in violations:
        table.add_row(v.code, v.severity, v.message)
    console.print(table)


@app.command()
def qa(
    video: Annotated[Path, typer.Option("--video", exists=True, readable=True)],
    manifest: Annotated[Path, typer.Option("--manifest", exists=True, readable=True)],
    analysis: Annotated[Path, typer.Option("--analysis", exists=True, readable=True)],
    cover: Annotated[
        Path | None,
        typer.Option("--cover", exists=True, readable=True),
    ] = None,
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", writable=True, resolve_path=True),
    ] = None,
    overlay_mask_dir: Annotated[
        Path | None,
        typer.Option("--overlay-mask-dir", exists=True, file_okay=False, resolve_path=True),
    ] = None,
) -> None:
    """Run visual QA on a preview render and write qa_strip / qa_ig_mask artifacts."""
    try:
        manifest_model = ReelManifest.model_validate(_load_json(manifest))
        analysis_model = AnalysisResult.model_validate(_load_json(analysis))
    except ValidationError as exc:
        console.print("[red]Parse error[/red]")
        console.print(str(exc))
        raise typer.Exit(code=1) from exc
    except json.JSONDecodeError as exc:
        console.print(f"[red]Invalid JSON: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    destination = out_dir if out_dir is not None else video.parent
    try:
        report = generate_qa_artifacts(
            video,
            manifest_model,
            analysis_model,
            cover,
            destination,
            overlay_mask_dir=overlay_mask_dir,
        )
    except QaRuntimeError as exc:
        console.print(f"[red]QA failed[/red]: {exc}")
        raise typer.Exit(code=1) from exc

    _print_qa_violations(report.violations)
    console.print(f"[bold]QA IG mask:[/bold] {report.qa_ig_mask_path}")
    raise typer.Exit(code=0 if report.passed else 1)


@app.command()
def render(
    manifest: Annotated[
        Path | None,
        typer.Option("--manifest", exists=True, readable=True),
    ] = None,
    analysis: Annotated[
        Path | None,
        typer.Option("--analysis", exists=True, readable=True),
    ] = None,
    broll_index: Annotated[
        Path | None,
        typer.Option("--broll-index", exists=True, readable=True),
    ] = None,
    mode: Annotated[str, typer.Option("--mode")] = "preview",
    skip_qa: Annotated[bool, typer.Option("--skip-qa", help="Skip post-render visual QA.")] = False,
) -> None:
    """Render a reel preview or final export with publishing kit artifacts."""
    if mode not in {"preview", "final"}:
        console.print("[red]--mode must be preview or final[/red]")
        raise typer.Exit(code=1)

    if manifest is None or analysis is None:
        console.print("[red]--manifest and --analysis are required[/red]")
        raise typer.Exit(code=1)

    try:
        manifest_model = ReelManifest.model_validate(_load_json(manifest))
        analysis_model = AnalysisResult.model_validate(_load_json(analysis))
        index_model = (
            BrollIndex.model_validate(_load_json(broll_index)) if broll_index else None
        )
    except ValidationError as exc:
        console.print("[red]Parse error[/red]")
        console.print(str(exc))
        raise typer.Exit(code=1) from exc
    except json.JSONDecodeError as exc:
        console.print(f"[red]Invalid JSON: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    try:
        outputs = render_reel(
            manifest_model,
            analysis_model,
            broll_index=index_model,
            work_dir=Path("work"),
            export_dir=Path("Export"),
            mode=mode,  # type: ignore[arg-type]
            skip_qa=skip_qa,
        )
    except (RenderError, MediaPrepError, RuntimeError, QaRuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if outputs.preview_mp4:
        console.print(f"[green]preview[/green] {outputs.preview_mp4}")
    if outputs.final_mp4:
        console.print(f"[green]final[/green] {outputs.final_mp4}")
    if outputs.srt:
        console.print(f"[green]srt[/green] {outputs.srt}")
    if outputs.qa_ig_mask_path is not None:
        console.print(f"[bold]QA IG mask:[/bold] {outputs.qa_ig_mask_path}")
    exit_code = 0
    if mode == "preview" and not skip_qa and outputs.qa_passed is False:
        _print_qa_violations(outputs.qa_violations)
        exit_code = 1
    raise typer.Exit(code=exit_code)


if __name__ == "__main__":
    app()