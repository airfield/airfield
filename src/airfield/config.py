import os
import platform
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import typer
import yaml

AIRFIELD_CONFIG = "airfield.yaml"
AIRFIELD_LOCAL_CONFIG = ".air"
# Plain-text copies of airfield.io pages, shipped inside the package for
# `airfield guide`. scripts/copy_guide.py makes them; edit the pages instead.
GUIDE_DIR = "guide"
# Overridable so forks, mirrors, and air-gapped sites can point at their own
# packages repository.
PACKAGES_GITHUB_REPO = os.environ.get(
    "AIRFIELD_PACKAGES_REPO", "https://github.com/airfield/packages.git"
)


def is_arm_mac() -> bool:
    if platform.system() != "Darwin":
        return False
    if platform.machine() in ("arm64", "aarch64"):
        return True
    try:
        # sysctl -n hw.optional.arm64 returns 1 on Apple Silicon
        res = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip() == "1":
            return True
    except Exception:
        pass
    return False


def is_arm64() -> bool:
    return platform.machine().lower() in ("arm64", "aarch64")




def _xdg_home(env_name: str, fallback_suffix: str) -> Path:
    value = os.environ.get(env_name)
    if value:
        return Path(value).expanduser()
    return Path.home() / fallback_suffix


def xdg_config_root() -> Path:
    root = _xdg_home("XDG_CONFIG_HOME", ".config") / "airfield"
    root.mkdir(parents=True, exist_ok=True)
    return root


def xdg_cache_root() -> Path:
    root = _xdg_home("XDG_CACHE_HOME", ".cache") / "airfield"
    root.mkdir(parents=True, exist_ok=True)
    return root


def xdg_data_root() -> Path:
    root = _xdg_home("XDG_DATA_HOME", ".local/share") / "airfield"
    root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_airfield_runtime_dirs() -> None:
    xdg_config_root()
    xdg_cache_root()
    xdg_data_root()


def _airfield_source_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _local_packages_root() -> Optional[Path]:
    candidate = _airfield_source_root().parent / "packages"
    if candidate.exists() and candidate.is_dir():
        return candidate
    return None


def _cached_packages_root() -> Path:
    cache_root = xdg_cache_root() / "packages"
    if cache_root.exists():
        return cache_root

    cache_root.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["git", "clone", "--depth=1", PACKAGES_GITHUB_REPO, str(cache_root)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "unknown error").strip()
        raise RuntimeError(
            f"Unable to locate a local packages repository at {_airfield_source_root().parent / 'packages'} "
            f"and cloning {PACKAGES_GITHUB_REPO} failed: {details}"
        )
    return cache_root


def packages_repo_root() -> Path:
    local = _local_packages_root()
    if local is not None:
        return local
    return _cached_packages_root()


def pull_packages_repo() -> Path:
    """git pull the shared packages checkout (sibling checkout or cache clone).

    --ff-only and no URL fallback: a bare-URL `git pull` would merge the
    remote's default branch into whatever branch the checkout is on — exactly
    wrong for forks doing manifest work on a branch. Surface git's error and
    let the user resolve their checkout instead.
    """
    repo = packages_repo_root()
    if (repo / ".git").exists():
        result = subprocess.run(
            ["git", "-C", str(repo), "pull", "--ff-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            details = (result.stderr or result.stdout or "unknown error").strip()
            raise RuntimeError(f"Failed to pull packages repository at {repo}: {details}")
    return repo


def _load_yaml(path: Path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        return None
    return None


def _save_yaml(path: Path, data: dict):
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, sort_keys=False)


def _airfield_kind_in_dir(path: Path) -> Optional[str]:
    cfg = path / AIRFIELD_CONFIG
    if cfg.exists():
        data = _load_yaml(cfg)
        if isinstance(data, dict):
            kind = data.get("kind")
            if kind in {"project", "package"}:
                return kind

            # Heuristic fallback for configs without explicit kind.
            if "source_path" in data:
                return "package"
            return "project"

    return None


def find_project_root(start: Optional[Path] = None) -> Optional[Path]:
    """Find the nearest Airfield project root by walking parent directories."""
    current = (start or Path.cwd()).resolve()

    if current.is_file():
        current = current.parent

    for candidate in [current, *current.parents]:
        if _airfield_kind_in_dir(candidate) == "project":
            return candidate
    return None


def find_package_root(start: Optional[Path] = None) -> Optional[Path]:
    """Find the nearest Airfield package root by walking parent directories."""
    current = (start or Path.cwd()).resolve()

    if current.is_file():
        current = current.parent

    for candidate in [current, *current.parents]:
        if _airfield_kind_in_dir(candidate) == "package":
            return candidate
    return None


def require_project_root(start: Optional[Path] = None) -> Path:
    root = find_project_root(start)
    if root is None:
        raise typer.BadParameter(
            "Not inside an Airfield project. Run 'airfield project init' first or cd into a project root."
        )
    return root


def load_project_config(root: Path) -> dict:
    config_path = root / AIRFIELD_CONFIG
    data = _load_yaml(config_path)
    return data if isinstance(data, dict) else {}


def save_project_config(root: Path, data: dict):
    config_path = root / AIRFIELD_CONFIG
    _save_yaml(config_path, data)


def require_package_root(start: Optional[Path] = None) -> Path:
    root = find_package_root(start)
    if root is None:
        raise typer.BadParameter(
            "Not inside an Airfield package. Run 'airfield package init' first or cd into a package root."
        )
    return root


def packages_dir(root: Path) -> Path:
    return root / "packages"


def dependencies_dir(root: Path, target_device: str) -> Path:
    local_root = root / "dependencies" / target_device
    if local_root.exists() and any(local_root.glob("*.yaml")):
        return local_root
    return packages_repo_root() / target_device


def dependency_search_paths(root: Path, target_device: str) -> List[Path]:
    """Return an ordered list of paths to search for dependency manifests."""
    paths: List[Path] = []

    # 1. Local project/package specific target
    local_target = root / "dependencies" / target_device
    if local_target.exists():
        paths.append(local_target)

    # 2. Local project/package xplatform
    local_xplatform = root / "dependencies" / "xplatform"
    if local_xplatform.exists():
        paths.append(local_xplatform)

    # 3. Global specific target
    global_target = packages_repo_root() / target_device
    if global_target.exists():
        paths.append(global_target)

    # 4. Global xplatform
    global_xplatform = packages_repo_root() / "xplatform"
    if global_xplatform.exists():
        paths.append(global_xplatform)

    return paths


def plans_dir(root: Path) -> Path:
    return root / "plans"


def plan_names(root: Path) -> List[str]:
    """The project's plans, by name: plans/<name>.yaml, sorted."""
    p_dir = plans_dir(root)
    return sorted(p.stem for p in p_dir.glob("*.yaml")) if p_dir.is_dir() else []


def complete_plan_name(incomplete: str) -> List[str]:
    """Tab completion for a plan argument: the plans of the project the shell
    is in. Outside a project there are none, and the shell falls back to file
    names."""
    try:
        root = find_project_root()
        names = plan_names(root) if root is not None else []
    except Exception:  # never print a traceback over the prompt
        return []
    return [name for name in names if name.startswith(incomplete)]


def project_scripts(root: Path, *, strict: bool = False) -> Dict[str, Dict[str, str]]:
    """Return normalized `scripts:` entries from a project's airfield.yaml.

    Each entry accepts either a command string or a mapping with `cmd` (required)
    and optional `description` and `workdir`.
    """
    data = load_project_config(root)
    raw_scripts = data.get("scripts")
    if raw_scripts is None:
        return {}
    if not isinstance(raw_scripts, dict):
        if strict:
            raise typer.BadParameter("'scripts' in airfield.yaml must be a mapping of script names to commands.")
        return {}

    scripts: Dict[str, Dict[str, str]] = {}
    for raw_name, raw_entry in raw_scripts.items():
        name = str(raw_name).strip()
        if not name:
            if strict:
                raise typer.BadParameter("Script names in airfield.yaml must be non-empty strings.")
            continue

        if isinstance(raw_entry, str):
            cmd = raw_entry.strip()
            description = ""
            workdir = ""
        elif isinstance(raw_entry, dict):
            raw_cmd = raw_entry.get("cmd")
            cmd = raw_cmd.strip() if isinstance(raw_cmd, str) else ""
            raw_desc = raw_entry.get("description")
            description = raw_desc.strip() if isinstance(raw_desc, str) else ""
            raw_workdir = raw_entry.get("workdir")
            workdir = raw_workdir.strip() if isinstance(raw_workdir, str) else ""
        else:
            if strict:
                raise typer.BadParameter(
                    f"Script '{name}' must be a command string or mapping with 'cmd'."
                )
            continue

        if not cmd:
            if strict:
                raise typer.BadParameter(f"Script '{name}' must define a non-empty 'cmd'.")
            continue

        scripts[name] = {
            "cmd": cmd,
            "description": description,
            "workdir": workdir,
        }

    return scripts


def project_script_names(root: Path) -> List[str]:
    """The project's host scripts from airfield.yaml, sorted."""
    return sorted(project_scripts(root).keys())


def complete_project_script_name(incomplete: str) -> List[Union[str, Tuple[str, str]]]:
    """Tab completion for a host script name defined in the project's airfield.yaml."""
    try:
        root = find_project_root()
        scripts = project_scripts(root) if root is not None else {}
    except Exception:  # never print a traceback over the prompt
        return []
    return [
        (name, info["description"]) if info["description"] else name
        for name, info in sorted(scripts.items())
        if name.startswith(incomplete)
    ]
