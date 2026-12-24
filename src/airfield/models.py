import re
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field, PrivateAttr, TypeAdapter, ValidationError, field_validator

from airfield.ros_distros import ROS_DISTROS, SUPPORTED_ROS_DISTROS  # noqa: F401 (re-exported)


_ARCH_KEY_ALIASES: Dict[str, str] = {
    "arm64": "arm64",
    "aarch64": "arm64",
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "default": "default",
}


def normalize_arch_key(arch: str) -> str:
    """Normalize target architecture names (aarch64 -> arm64, amd64 -> x86_64)."""
    cleaned = str(arch).strip().lower()
    return _ARCH_KEY_ALIASES.get(cleaned, cleaned)


def parse_arch_base_image(
    raw: Any, source: str = "airfield.yaml"
) -> Optional[Union[str, Dict[str, str]]]:
    """Validate a scalar or per-architecture ``base_image`` config value."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, dict):
        cleaned: Dict[str, str] = {}
        for raw_key, raw_val in raw.items():
            key_str = str(raw_key).strip().lower()
            if key_str not in _ARCH_KEY_ALIASES:
                raise ValueError(
                    f"base_image in {source} has unknown architecture key {raw_key!r}; "
                    "expected x86_64, arm64, or default"
                )
            norm_key = _ARCH_KEY_ALIASES[key_str]
            if norm_key in cleaned:
                raise ValueError(
                    f"base_image in {source} defines architecture '{norm_key}' more than once"
                )
            if raw_val is None:
                continue
            if not isinstance(raw_val, str):
                raise ValueError(
                    f"base_image.{raw_key} in {source} must be a string (got {raw_val!r})"
                )
            val = raw_val.strip()
            if val:
                cleaned[norm_key] = val
        return cleaned or None
    raise ValueError(
        f"base_image in {source} must be a string or a mapping of architecture to image name "
        f"(got {raw!r})"
    )


def parse_arch_pull_base_image(
    raw: Any, source: str = "airfield.yaml"
) -> Optional[Union[bool, Dict[str, bool]]]:
    """Validate a scalar or per-architecture ``pull_base_image`` config value."""
    if raw is None:
        return None
    bool_adapter = TypeAdapter(bool)
    if isinstance(raw, dict):
        cleaned: Dict[str, bool] = {}
        for raw_key, raw_val in raw.items():
            key_str = str(raw_key).strip().lower()
            if key_str not in _ARCH_KEY_ALIASES:
                raise ValueError(
                    f"pull_base_image in {source} has unknown architecture key {raw_key!r}; "
                    "expected x86_64, arm64, or default"
                )
            norm_key = _ARCH_KEY_ALIASES[key_str]
            if norm_key in cleaned:
                raise ValueError(
                    f"pull_base_image in {source} defines architecture '{norm_key}' more than once"
                )
            if raw_val is None:
                continue
            try:
                cleaned[norm_key] = bool_adapter.validate_python(raw_val)
            except ValidationError:
                raise ValueError(
                    f"pull_base_image.{raw_key} in {source} must be true or false "
                    f"(got {raw_val!r})"
                )
        return cleaned or None
    try:
        return bool_adapter.validate_python(raw)
    except ValidationError:
        raise ValueError(
            f"pull_base_image in {source} must be true or false (got {raw!r})"
        )


def resolve_arch_base_image(
    value: Optional[Union[str, Dict[str, str]]], target_device: str
) -> Optional[str]:
    """Pick the configured ``base_image`` for ``target_device``, or None."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        norm = normalize_arch_key(target_device)
        normalized_map = {normalize_arch_key(k): v for k, v in value.items() if isinstance(v, str) and v.strip()}
        chosen = normalized_map.get(norm)
        if chosen is None:
            chosen = normalized_map.get("default")
        return chosen.strip() if isinstance(chosen, str) and chosen.strip() else None
    return None


def resolve_arch_pull_base_image(
    value: Optional[Union[bool, Dict[str, bool]]], target_device: str
) -> Optional[bool]:
    """Pick the configured ``pull_base_image`` for ``target_device``, or None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, dict):
        norm = normalize_arch_key(target_device)
        normalized_map = {normalize_arch_key(k): v for k, v in value.items() if isinstance(v, bool)}
        if norm in normalized_map:
            return normalized_map[norm]
        return normalized_map.get("default")
    return None


_DEP_SPEC_PATTERN = re.compile(r"^([A-Za-z0-9_.-]+)\s*(.*)$")

# An `apt:` entry is a package name, optionally pinned (`foo=1.2-3`) or targeted
# at a suite (`foo/noble-backports`). Shell variables are allowed and expanded at
# build time: `ros-$ROS_DISTRO-nav2-bringup` is how a manifest stays usable
# across distros. Spaces are not, which is what keeps a shell command out.
_APT_VAR = r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?"
_APT_NAME = rf"(?:[a-z0-9+.\-]|{_APT_VAR})+"
_APT_SPEC_PATTERN = re.compile(rf"^{_APT_NAME}(?:=[A-Za-z0-9+.:~\-]+|/[A-Za-z0-9.\-]+)?$")


class DependencySpec(BaseModel):
    raw: str
    name: str
    constraint: Optional[str] = None


def parse_dependency_spec(raw: str) -> DependencySpec:
    spec = raw.strip()
    if not spec:
        raise ValueError("Dependency entries must be non-empty strings")

    match = _DEP_SPEC_PATTERN.match(spec)
    if match is None:
        raise ValueError(f"Invalid dependency spec '{raw}'")

    name = match.group(1).strip()
    constraint = match.group(2).strip() or None
    if constraint and not constraint.startswith(("==", ">=", "<=", "~=", ">", "<", "!=")):
        raise ValueError(
            f"Invalid constraint in dependency spec '{raw}'. "
            "Use semantic version operators like ==, >=, <=, >, <, ~=, !="
        )

    return DependencySpec(raw=spec, name=name, constraint=constraint)


class HostDependency(BaseModel):
    name: str
    min_version: Optional[str] = None
    max_version: Optional[str] = None
    install_hint: Optional[str] = None
    required: bool = True
    mode: str = "any"


class Dependency(BaseModel):
    name: str
    version: str = "1.0.0"
    ros_versions: List[str] = Field(default_factory=list)
    # Requirement specs (e.g. "numpy", "flask>=3"), NOT commands. Every package's
    # pip entries are collected into a single `pip install` so the resolver sees
    # them together; separate installs each solve in isolation and silently
    # overwrite each other's versions (pip exits 0 on that, so the build goes
    # green with a broken image). Anything pip cannot express as a plain
    # requirement -- a custom index, a conditional install -- still belongs in
    # `user`/`system`, at the cost of being outside the shared resolve.
    pip: List[str] = Field(default_factory=list)
    # Apt package names, likewise collected across every dependency into a single
    # `apt-get install`. Two wins over a command per manifest: apt refuses a set
    # it cannot satisfy instead of resolving a conflict by quietly REMOVING a
    # package an earlier manifest installed (it exits 0 either way, and the
    # result passes `apt-get check` because nothing is broken -- something is
    # just missing), and one index refresh replaces one per dependency.
    apt: List[str] = Field(default_factory=list)
    system: List[str] = Field(default_factory=list)
    user: List[str] = Field(default_factory=list)
    host_dependencies: List[HostDependency] = Field(default_factory=list)
    # Set only on a dependency Airfield made up for a name that has no
    # manifest: the package.xml or airfield.yaml that listed it. What gets
    # installed was then translated from the name, so a failed install is
    # explained in those terms instead of leaving apt's bare "Unable to locate
    # package".
    inferred_from: Optional[str] = None
    # ...and how the name was translated: by a rule in rosdep's table
    # ("rosdep"), as a package released for the ROS distribution ("ros-index"),
    # or, with neither to go on, from the shape of the name alone ("rule").
    inferred_via: Optional[str] = None

    @field_validator("apt", mode="after")
    @classmethod
    def _validate_apt_specs(cls, specs: List[str]) -> List[str]:
        cleaned: List[str] = []
        for raw in specs:
            spec = str(raw).strip()
            if not spec:
                continue
            if not _APT_SPEC_PATTERN.match(spec):
                raise ValueError(
                    f"'apt' entries are package names, not shell commands (got '{spec}'). "
                    "Use e.g. 'libfoo-dev' or 'ros-$ROS_DISTRO-nav2-bringup'; "
                    "put real commands under 'system' or 'user'."
                )
            cleaned.append(spec)
        return cleaned

    @field_validator("pip", mode="after")
    @classmethod
    def _validate_pip_specs(cls, specs: List[str]) -> List[str]:
        cleaned: List[str] = []
        for raw in specs:
            spec = str(raw).strip()
            if not spec:
                continue
            # The common migration mistake is pasting the old command in here.
            # Catch it at load time rather than emitting a Dockerfile that tries
            # to `pip install python3 -m pip install foo`.
            if re.search(r"(^|\s)(pip|python3?|apt-get|sudo)(\s|$)", spec):
                raise ValueError(
                    f"'pip' entries are requirement specs, not shell commands (got '{spec}'). "
                    "Use e.g. 'numpy' or 'flask>=3'; put real commands under 'user' or 'system'."
                )
            cleaned.append(spec)
        return cleaned

    @classmethod
    def load(cls, path: Path) -> "Dependency":
        with open(path, "r") as f:
            data = yaml.safe_load(f)
        return cls(**data)

class Package(BaseModel):
    name: str
    # What the image needs beyond the package.xml files under source_path,
    # which are read on every command. Nothing in package.xml has to be
    # repeated here. A name needs a manifest only when apt cannot install it
    # by name (see dependency_resolver).
    dependencies: List[str] = Field(default_factory=list)
    dependency_constraints: Dict[str, str] = Field(default_factory=dict)
    # package.xml entries to leave out of the image (rosdep's --skip-keys):
    # for a wrapped upstream package whose manifest names something that
    # cannot be installed and is not actually needed.
    skip_dependencies: List[str] = Field(default_factory=list)
    source_path: str = "src"
    ros_distro: Optional[str] = None
    base_image: Optional[Union[str, Dict[str, str]]] = None
    # Whether `docker build` refreshes the base image from its registry
    # (`--pull`). Accepts either a boolean or a per-architecture mapping
    # (e.g. `{arm64: false}`). None = not set here: inherit the project's
    # setting when this package inherits the project's base_image, else pull.
    # Set false for a base image that is built locally and exists in no registry.
    pull_base_image: Optional[Union[bool, Dict[str, bool]]] = None
    # Extra args appended to the auto `colcon build` run by the container entry
    # wrapper, e.g. "--cmake-args -DCMAKE_BUILD_MODE=Hardware".
    colcon_args: Optional[str] = None
    # How newly-introduced pip conflicts are handled during build: strict|warn|off.
    # None inherits AIRFIELD_PIP_CHECK (default strict).
    pip_check: Optional[str] = None
    # Optional FastDDS XML profile path (absolute or relative to package/project root)
    # mounted read-only at /opt/airfield-fastdds.xml and exported via
    # FASTDDS_DEFAULT_PROFILES_FILE.
    fastdds_profile: Optional[str] = None
    # Optional Docker/Podman --cpuset-cpus override (or "none"/"off" to disable
    # automatic exclusion of kernel-isolated RT CPUs).
    cpuset_cpus: Optional[str] = None
    default_workdir: Optional[str] = None
    devices: List[str] = Field(default_factory=list)
    group_add: List[str] = Field(default_factory=list)
    run: Dict[str, str] = Field(default_factory=dict)
    # Not configuration: remarks from dependency resolution (a package.xml
    # entry that was ignored, a package.xml that could not be read), kept
    # until the image build prints them.
    _resolution_notes: List[str] = PrivateAttr(default_factory=list)

    @field_validator("base_image", mode="before")
    @classmethod
    def _validate_base_image(cls, value: Any) -> Optional[Union[str, Dict[str, str]]]:
        return parse_arch_base_image(value, source="package airfield.yaml")

    @field_validator("pull_base_image", mode="before")
    @classmethod
    def _validate_pull_base_image(cls, value: Any) -> Optional[Union[bool, Dict[str, bool]]]:
        return parse_arch_pull_base_image(value, source="package airfield.yaml")

    @classmethod
    def load(cls, path: Path) -> "Package":
        with open(path, "r") as f:
            data = yaml.safe_load(f)

        raw_deps = data.get("dependencies", [])
        cleaned_deps: List[str] = []
        constraints: Dict[str, str] = {}
        for d in raw_deps:
            dep_spec = parse_dependency_spec(str(d))
            cleaned_deps.append(dep_spec.name)
            if dep_spec.constraint:
                constraints[dep_spec.name] = dep_spec.constraint

        data["dependencies"] = cleaned_deps
        data["dependency_constraints"] = constraints
        data["skip_dependencies"] = [
            str(s).strip() for s in (data.get("skip_dependencies") or []) if str(s).strip()
        ]

        ros_distro = data.get("ros_distro")
        if isinstance(ros_distro, str):
            data["ros_distro"] = ros_distro.strip().lower() or None

        colcon_args = data.get("colcon_args")
        if isinstance(colcon_args, str):
            data["colcon_args"] = colcon_args.strip() or None

        pip_check = data.get("pip_check")
        if isinstance(pip_check, str):
            norm_pc = pip_check.strip().lower()
            if norm_pc and norm_pc not in {"strict", "warn", "off"}:
                raise ValueError(
                    f"pip_check in {path} must be one of strict, warn, off (got {pip_check!r})"
                )
            data["pip_check"] = norm_pc or None
        elif pip_check is not None:
            raise ValueError(f"pip_check in {path} must be a string (strict, warn, or off)")

        fastdds_profile = data.get("fastdds_profile")
        if isinstance(fastdds_profile, str):
            data["fastdds_profile"] = fastdds_profile.strip() or None

        cpuset_cpus = data.get("cpuset_cpus")
        if isinstance(cpuset_cpus, str):
            data["cpuset_cpus"] = cpuset_cpus.strip() or None

        # Devices (e.g. /dev/ttyACM0) and supplementary group ids/names are
        # normalized to clean string lists (YAML may parse GIDs as ints).
        data["devices"] = [str(d).strip() for d in (data.get("devices") or []) if str(d).strip()]
        data["group_add"] = [str(g).strip() for g in (data.get("group_add") or []) if str(g).strip()]

        raw_run = data.get("run", {})
        if raw_run is None:
            raw_run = {}
        if not isinstance(raw_run, dict):
            raise ValueError("'run' must be a mapping of run-name to command string")

        cleaned_run: Dict[str, str] = {}
        for raw_name, raw_command in raw_run.items():
            name = str(raw_name).strip()
            command = str(raw_command).strip()
            if not name:
                raise ValueError("Run command names must be non-empty strings")
            if not command:
                raise ValueError(f"Run command '{name}' must have a non-empty command string")
            cleaned_run[name] = command
        data["run"] = cleaned_run

        raw_default_workdir = data.get("default_workdir")
        if isinstance(raw_default_workdir, str):
            data["default_workdir"] = raw_default_workdir.strip() or None

        return cls(**data)

class Pane(BaseModel):
    package: Optional[str] = None
    cmd: Optional[str] = None


class Window(BaseModel):
    name: str
    layout: str = "main-vertical"
    panes: List[Union[str, Pane, None]] = Field(default_factory=list)
    pre_window: Optional[str] = None


class Plan(BaseModel):
    name: str
    packages: List[str] = Field(default_factory=list)
    windows: List[Window] = Field(default_factory=list)
    pre_window: Optional[str] = None
    
    @classmethod
    def load(cls, path: Path) -> "Plan":
        with open(path, "r") as f:
            data = yaml.safe_load(f)
        return cls(**data)
