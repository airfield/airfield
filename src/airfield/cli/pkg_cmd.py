import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

import typer
from airfield.config import is_arm_mac, is_arm64

from airfield.runtime import is_apptainer_engine
from airfield.cli.package_exec import (
    build_apptainer_exec_cmd,
    build_package_image,
    container_workdir,
    cpuset_runtime_args,
    docker_mount_args,
    entry_wrap_args,
    fastdds_runtime_args,
    find_shared_package_definition,
    gpu_runtime_args,
    in_airfield_container,
    resolve_package_context,
    run_container_foreground,
)


def run(
    package_name: Optional[str] = typer.Argument(None, help="Package name/path (or first word of command if inside a package)"),
    command: Optional[List[str]] = typer.Argument(None, help="Command to execute inside the package container"),
    target_device: str = typer.Option("arm64" if is_arm64() else "x86_64", "--target-device", help="Target architecture for dependency resolution"),
):
    """Run a command directly in the package container with source mounted."""
    if in_airfield_container():
        raise typer.BadParameter(
            "Already inside an Airfield container. "
            "Use the command directly on the host shell instead."
        )

    actual_package_name = package_name
    actual_command = command or []

    if package_name is not None:
        from airfield.config import find_package_root, AIRFIELD_CONFIG
        # Check if we are inside a package
        local_pkg_dir = find_package_root()
        if local_pkg_dir is not None:
            # We are inside a package. Is package_name actually a package or just part of the command?
            # If package_name is not a directory or a known package in a project, we assume it's part of the command.
            candidate = Path(package_name).expanduser()
            
            is_valid_package = False
            if candidate.exists() and (candidate / AIRFIELD_CONFIG).exists():
                is_valid_package = True
            else:
                from airfield.config import dependency_search_paths, find_project_root, packages_dir
                root = find_project_root()
                if root:
                    pkg_dir_candidate = packages_dir(root) / package_name
                    if pkg_dir_candidate.exists():
                        is_valid_package = True
                    elif find_shared_package_definition(
                        package_name, dependency_search_paths(root, target_device)
                    ) is not None:
                        # Shared package definition in the packages repo; it
                        # will be materialized by resolve_package_context.
                        is_valid_package = True

            if not is_valid_package:
                actual_package_name = None
                actual_command = [package_name] + actual_command

    if not actual_command:
        raise typer.BadParameter("Missing command to execute.")

    package_name = actual_package_name
    command = actual_command

    print(f"Loading package {package_name or '(auto)'}...")
    pkg_dir, pkg, deps, source_root = resolve_package_context(package_name, target_device=target_device)
    image_name = build_package_image(pkg_dir, pkg, deps, target_device=target_device)

    mount_args = docker_mount_args(pkg_dir, pkg, source_root, target_device)
    fastdds_mounts, fastdds_envs = fastdds_runtime_args(pkg_dir, pkg)
    mount_args = [*mount_args, *fastdds_mounts]
    runtime_gpu_args = gpu_runtime_args()
    runtime_cpu_args = cpuset_runtime_args(pkg, pkg_dir)
    command_text = shlex.join(command)
    entry_env_args, container_cmd = entry_wrap_args(pkg, command_text)
    entry_env_args = [*entry_env_args, *fastdds_envs]
    print(f"Build successful. Running command in {image_name}: {command_text}")

    if is_arm_mac():
        run_cmd = [
            "container", "run", "-i", "--rm",
            *mount_args,
            *entry_env_args,
            "-w", container_workdir(pkg),
            *runtime_gpu_args,
            image_name,
            *container_cmd,
        ]
        returncode = run_container_foreground(run_cmd)
    elif is_apptainer_engine():
        with tempfile.TemporaryDirectory(prefix="airfield-home-") as tmp_home:
            run_cmd = build_apptainer_exec_cmd(
                image_name=image_name,
                mount_args=mount_args,
                env_args=entry_env_args,
                workdir=container_workdir(pkg),
                gpu_args=runtime_gpu_args,
                container_cmd=container_cmd,
                ephemeral_home=Path(tmp_home),
            )
            returncode = run_container_foreground(run_cmd)
    else:
        run_cmd = [
            "docker", "run", "-i", "--rm",
            "--group-add", "0",
            "--ipc=host", "--network=host",
            *runtime_cpu_args,
            *mount_args,
            *entry_env_args,
            "-w", container_workdir(pkg),
            *runtime_gpu_args,
            image_name,
            *container_cmd,
        ]
        returncode = run_container_foreground(run_cmd)
    if returncode != 0:
        raise typer.Exit(returncode)
