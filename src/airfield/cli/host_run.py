import shlex
import subprocess
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from airfield.config import (
    complete_project_script_name,
    project_scripts,
    require_project_root,
)

console = Console()


def _resolve_workdir(project_root: Path, configured_workdir: str) -> Path:
    if not configured_workdir:
        return project_root
    candidate = Path(configured_workdir).expanduser()
    if candidate.is_absolute():
        return candidate
    return (project_root / candidate).resolve()


def _print_available_scripts(scripts: dict) -> None:
    if not scripts:
        console.print("[yellow]No host scripts defined under 'scripts:' in airfield.yaml.[/yellow]")
        return

    table = Table(show_header=False, box=None, padding=(0, 1))
    for name, info in sorted(scripts.items()):
        detail = info["description"] or info["cmd"]
        table.add_row(f"[bold cyan]{name}[/bold cyan]", f"[dim]{detail}[/dim]")

    console.print("")
    console.print(Panel(
        table,
        title="Available host scripts",
        title_align="left",
        expand=False,
    ))
    console.print("")


def run(
    script_name: Optional[str] = typer.Argument(
        None,
        help="Name of the host script from the project's airfield.yaml",
        autocompletion=complete_project_script_name,
    ),
    args: Optional[List[str]] = typer.Argument(
        None,
        help="Extra arguments passed to the script (use -- before flags)",
    ),
):
    """Run a host script defined in the project's airfield.yaml outside any container."""
    root = require_project_root()
    scripts = project_scripts(root, strict=True)

    if script_name is None:
        _print_available_scripts(scripts)
        return

    entry = scripts.get(script_name)
    if entry is None:
        available = ", ".join(sorted(scripts.keys())) if scripts else "(none)"
        raise typer.BadParameter(
            f"Unknown host script '{script_name}'. Available host scripts: {available}"
        )

    from airfield.cli.package_exec import in_airfield_container

    if in_airfield_container():
        console.print("[red]Host scripts must be run on the host shell, outside an Airfield container.[/red]")
        raise typer.Exit(1)

    command_text = entry["cmd"]
    if args:
        command_text = f"{command_text} {shlex.join(args)}"

    workdir = _resolve_workdir(root, entry["workdir"])
    console.print(f"Running host script [bold]{script_name}[/bold] in [dim]{workdir}[/dim]:")
    console.print(f"  [blue]> {command_text}[/blue]")

    try:
        result = subprocess.run(["/bin/bash", "-lc", command_text], cwd=str(workdir))
    except KeyboardInterrupt:
        raise typer.Exit(130)

    if result.returncode != 0:
        raise typer.Exit(result.returncode)
