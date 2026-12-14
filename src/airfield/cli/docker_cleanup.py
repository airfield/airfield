import subprocess
import json
from pathlib import Path

from airfield.config import AIRFIELD_CONFIG, is_arm_mac
from airfield.runtime import apptainer_images_dir, is_apptainer_engine


def cleanup_package_container_artifacts(package_root: Path) -> None:
    from airfield.models import Package

    manifest = package_root / AIRFIELD_CONFIG

    if not manifest.exists():
        return

    pkg = Package.load(manifest)
    if not is_arm_mac() and is_apptainer_engine():
        images_dir = apptainer_images_dir(ensure=False)
        if images_dir.exists():
            for sif in images_dir.glob(f"airfield-pkg-{pkg.name}_*.sif"):
                try:
                    sif.unlink()
                except OSError:
                    pass
        return

    image_name = f"airfield-pkg-{pkg.name}:latest"

    engine = "container" if is_arm_mac() else "docker"

    result = subprocess.run(
        [engine, "ps", "-aq", "--filter", f"ancestor={image_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        container_ids = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if container_ids:
            subprocess.run([engine, "rm", "-f", *container_ids], check=False)

    if is_arm_mac():
        subprocess.run([engine, "image", "rm", "-f", image_name], check=False)
    else:
        # Besides :latest, the image carries a tag named after its recipe
        # (airfield-pkg-<name>:<fingerprint>); remove whichever exist.
        listed = subprocess.run(
            [engine, "images", "--format", "{{.Repository}}:{{.Tag}}", f"airfield-pkg-{pkg.name}"],
            capture_output=True,
            text=True,
            check=False,
        )
        names = {image_name}
        if listed.returncode == 0 and isinstance(listed.stdout, str):
            names.update(line.strip() for line in listed.stdout.splitlines() if line.strip())
        subprocess.run([engine, "rmi", "-f", *sorted(names)], check=False)


from typing import Optional

def cleanup_all_airfield_containers(until: Optional[str] = None) -> int:
    if not is_arm_mac() and is_apptainer_engine():
        return 0
    if is_arm_mac():
        result = subprocess.run(
            ["container", "image", "list", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return 0

        try:
            images_data = json.loads(result.stdout)
        except Exception:
            images_data = []

        image_names = []
        for img in images_data:
            refs = img.get("references", [])
            for ref in refs:
                if ref.startswith("airfield-pkg-"):
                    image_names.append(ref)
    else:
        result = subprocess.run(
            ["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return 0

        image_names = []
        for line in result.stdout.splitlines():
            image_name = line.strip()
            if image_name.startswith("airfield-pkg-"):
                image_names.append(image_name)

    engine = "container" if is_arm_mac() else "docker"
    removed = 0
    for image_name in sorted(set(image_names)):
        ps_cmd = [engine, "ps", "-aq", "--filter", f"ancestor={image_name}"]
        if until:
            ps_cmd.extend(["--filter", f"until={until}"])

        container_result = subprocess.run(
            ps_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        if container_result.returncode != 0:
            continue

        container_ids = [line.strip() for line in container_result.stdout.splitlines() if line.strip()]
        if container_ids:
            subprocess.run([engine, "rm", "-f", *container_ids], check=False)
            removed += len(container_ids)

    return removed