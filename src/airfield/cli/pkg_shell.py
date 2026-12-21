import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from airfield.config import is_arm_mac, is_arm64

from airfield.runtime import is_apptainer_engine
from airfield.cli.package_exec import (
    build_apptainer_exec_cmd,
    build_package_image,
    container_workdir,
    cpuset_runtime_args,
    docker_mount_args,
    fastdds_runtime_args,
    gpu_runtime_args,
    in_airfield_container,
    resolve_package_context,
    scrub_stale_fastdds_shm_ports,
    shell_wrap_args,
)

console = Console()


def run(
    package_name: Optional[str] = typer.Argument(None, help="Package name/path (or use '.' for current package)"),
    target_device: str = typer.Option("arm64" if is_arm64() else "x86_64", "--target-device", help="Target architecture for dependency resolution"),
):
    """Open an interactive shell in the package container with source mounted."""
    if in_airfield_container():
        raise typer.BadParameter(
            "Already inside an Airfield container. "
            "You are already in the container environment; use a nested shell or exit to return to the host."
        )

    console.print(f"[dim]Loading package {package_name or '(auto)'}...[/dim]")
    pkg_dir, pkg, deps, source_root = resolve_package_context(package_name, target_device=target_device)
    image_name = build_package_image(pkg_dir, pkg, deps, target_device=target_device)

    console.print(f"Build successful. Opening shell in [cyan]{image_name}[/cyan]...")
    mount_args = docker_mount_args(pkg_dir, pkg, source_root, target_device)
    fastdds_mounts, fastdds_envs = fastdds_runtime_args(pkg_dir, pkg)
    mount_args = [*mount_args, *fastdds_mounts]
    runtime_gpu_args = gpu_runtime_args()
    runtime_cpu_args = cpuset_runtime_args(pkg, pkg_dir)
    user_env_args, shell_cmd = shell_wrap_args()
    user_env_args = [*user_env_args, *fastdds_envs]
    if is_arm_mac():
        run_cmd = [
            "container", "run", "-it", "--rm",
            *mount_args,
            *user_env_args,
            "-w", container_workdir(pkg),
            *runtime_gpu_args,
            image_name,
            *shell_cmd,
        ]
        result = subprocess.run(run_cmd)
    elif is_apptainer_engine():
        with tempfile.TemporaryDirectory(prefix="airfield-home-") as tmp_home:
            run_cmd = build_apptainer_exec_cmd(
                image_name=image_name,
                mount_args=mount_args,
                env_args=user_env_args,
                workdir=container_workdir(pkg),
                gpu_args=runtime_gpu_args,
                container_cmd=shell_cmd,
                ephemeral_home=Path(tmp_home),
            )
            result = subprocess.run(run_cmd)
    else:
        scrub_stale_fastdds_shm_ports()
        run_cmd = [
            "docker", "run", "-it", "--rm",
            "--group-add", "0",
            "--ipc=host", "--network=host",
            *runtime_cpu_args,
            *mount_args,
            *user_env_args,
            "-w", container_workdir(pkg),
            *runtime_gpu_args,
            image_name,
            *shell_cmd,
        ]
        result = subprocess.run(run_cmd)
    if result.returncode != 0:
        raise typer.Exit(result.returncode)
