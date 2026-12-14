from __future__ import annotations

import os
import pwd
import shutil
from pathlib import Path
from typing import Optional

from airfield.config import is_arm_mac, xdg_data_root

VALID_ENGINES = ("docker", "container", "apptainer", "singularity")
APPTAINER_ENGINES = ("apptainer", "singularity")


def detect_container_engine() -> str:
    """Detect the active container engine on this host.

    Precedence:
    1. Explicit ``AIRFIELD_CONTAINER_ENGINE`` override (when valid).
    2. Apple Silicon macOS ``container`` tool.
    3. ``docker`` on ``PATH`` (or a docker-compatible symlink such as podman).
    4. ``apptainer`` on ``PATH``.
    5. ``singularity`` on ``PATH``.
    6. Fallback ``"docker"`` so callers report missing-docker diagnostics as before.
    """
    override = (os.environ.get("AIRFIELD_CONTAINER_ENGINE") or "").strip().lower()
    if override:
        if override in VALID_ENGINES:
            return override
        print(
            f"[WARN] Ignoring AIRFIELD_CONTAINER_ENGINE={override!r}: "
            f"expected one of {', '.join(VALID_ENGINES)}."
        )

    if is_arm_mac():
        return "container"

    if shutil.which("docker") is not None:
        return "docker"
    if shutil.which("apptainer") is not None:
        return "apptainer"
    if shutil.which("singularity") is not None:
        return "singularity"
    return "docker"


def is_apptainer_engine(engine: Optional[str] = None) -> bool:
    selected = (engine or detect_container_engine()).strip().lower()
    return selected in APPTAINER_ENGINES


def apptainer_binary(engine: Optional[str] = None) -> str:
    """Return the Apptainer/Singularity CLI binary name to invoke."""
    selected = (engine or detect_container_engine()).strip().lower()
    if selected == "singularity":
        if shutil.which("singularity") is not None or shutil.which("apptainer") is None:
            return "singularity"
        return "apptainer"
    if shutil.which("apptainer") is not None:
        return "apptainer"
    if shutil.which("singularity") is not None:
        return "singularity"
    return "apptainer"


def apptainer_images_dir(ensure: bool = True) -> Path:
    """Directory storing built/pulled Apptainer ``.sif`` package images."""
    override = (os.environ.get("AIRFIELD_APPTAINER_IMAGE_DIR") or "").strip()
    if override:
        root = Path(override).expanduser()
    else:
        root = xdg_data_root() / "images"
    if ensure:
        root.mkdir(parents=True, exist_ok=True)
    return root


def apptainer_sif_path(package_name: str, tag: str) -> Path:
    return apptainer_images_dir(ensure=False) / f"airfield-pkg-{package_name}_{tag}.sif"


def apptainer_latest_path(package_name: str) -> Path:
    return apptainer_images_dir(ensure=False) / f"airfield-pkg-{package_name}_latest.sif"


def apptainer_build_restriction_hint(output: str) -> Optional[str]:
    """Explain Ubuntu 24.04 AppArmor / subuid build failures on Apptainer."""
    text = (output or "").lower()
    if (
        "could not write info to setgroups" in text
        or "error while waiting event for user namespace mappings" in text
        or ("while running %post section" in text and "permission denied" in text)
    ):
        return (
            "[airfield] Apptainer local recipe build was blocked by the host's user-namespace / AppArmor policy\n"
            "[airfield] (this host lacks /etc/subuid mapping or AppArmor permission for unprivileged root-mapped builds).\n"
            "[airfield] Options:\n"
            "[airfield]   1. Use a shared OCI registry (`image_registry:` in airfield.yaml or $AIRFIELD_IMAGE_REGISTRY):\n"
            "[airfield]      build & push on a Docker host (`airfield package build <pkg> --push`),\n"
            "[airfield]      then pull and run directly on this machine with Apptainer.\n"
            "[airfield]   2. Ask a system administrator to either configure /etc/subuid for your account\n"
            "[airfield]      or allow `/usr/bin/apptainer` in the AppArmor profile for unprivileged userns."
        )
    return None


def detect_apptainer_build_restriction() -> Optional[str]:
    """Read-only check for hosts where AppArmor blocks unprivileged Apptainer %post builds."""
    restrict_path = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
    try:
        if not restrict_path.exists() or restrict_path.read_text(encoding="utf-8").strip() != "1":
            return None
    except OSError:
        return None

    username = pwd.getpwuid(os.getuid()).pw_name
    subuid_path = Path("/etc/subuid")
    try:
        if subuid_path.exists():
            for line in subuid_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith(f"{username}:"):
                    return None
    except OSError:
        pass

    apparmor_profile = Path("/etc/apparmor.d/apptainer")
    try:
        if apparmor_profile.exists():
            content = apparmor_profile.read_text(encoding="utf-8", errors="replace")
            # Match literal /usr/bin/apptainer or brace-expanded paths such as
            # /usr/{bin/apptainer,libexec/apptainer/bin/starter{,-suid}}.
            if (
                "/usr/bin/apptainer" in content
                or ("bin/apptainer" in content and "userns" in content)
            ):
                return None
    except OSError:
        pass

    local_profile = Path("/etc/apparmor.d/local/apptainer")
    try:
        if local_profile.exists():
            local_content = local_profile.read_text(encoding="utf-8", errors="replace")
            if "userns" in local_content:
                return None
    except OSError:
        pass

    return (
        "host AppArmor restricts unprivileged userns and no /etc/subuid entry exists for "
        f"'{username}'; pulling OCI images (`image_registry`) and `apptainer exec` work, "
        "but local `apptainer build` from a .def recipe may fail with setgroups Permission denied"
    )
