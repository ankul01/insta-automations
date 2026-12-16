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


if __name__ == "__main__":
    app()