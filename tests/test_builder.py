import pytest
from pathlib import Path
from airfield.models import Package, Dependency
from airfield.builder import Builder

def test_builder_generate_dockerfile_includes_force_ipv4(mocker):
    # Arrange
    mocker.patch("airfield.builder.is_arm_mac", return_value=True)
    package = Package(name="test_pkg")
    dependencies = []
    builder = Builder(package=package, dependencies=dependencies, target_device="x86_64")

    # Act
    dockerfile = builder.generate_dockerfile()

    # Assert
    assert "RUN echo 'Acquire::ForceIPv4 \"true\";' > /etc/apt/apt.conf.d/99force-ipv4" in dockerfile


def test_builder_generate_dockerfile_cache_mounts_enabled():
    package = Package(name="test_pkg")
    dependencies = []
    builder = Builder(package=package, dependencies=dependencies, target_device="x86_64")

    # Act with cache mounts enabled
    dockerfile_cache = builder.generate_dockerfile(cache_mounts_enabled=True)
    assert "RUN --mount=type=cache" in dockerfile_cache

    # Act with cache mounts disabled
    dockerfile_no_cache = builder.generate_dockerfile(cache_mounts_enabled=False)
    assert "RUN --mount=type=cache" not in dockerfile_no_cache

def test_builder_build_command_selection(mocker, tmp_path):
    package = Package(name="test_pkg")
    dependencies = []
    builder = Builder(package=package, dependencies=dependencies, target_device="arm64")

    # Mock subprocess.run in builder to avoid calling docker/container CLI
    mock_run = mocker.patch("airfield.builder.subprocess.run")
    mock_run.return_value.returncode = 0
    mock_run.return_value.stdout = "Docker version 20.10.7"
    
    mock_run_progress = mocker.patch("airfield.builder.run_build_with_progress")

    # 1. On non-ARM Mac: should use docker build
    mocker.patch("airfield.builder.is_arm_mac", return_value=False)
    builder.build(context_dir=tmp_path)
    
    # Check the build command passed to run_build_with_progress
    build_call = mock_run_progress.call_args[1]["cmd"]
    assert "docker" in build_call
    assert "build" in build_call
    assert "--platform" in build_call

    # 2. On ARM Mac: should use container build
    mocker.patch("airfield.builder.is_arm_mac", return_value=True)
    builder.build(context_dir=tmp_path)
    
    build_call = mock_run_progress.call_args[1]["cmd"]
    assert "container" in build_call
    assert "build" in build_call
    assert "--arch" in build_call


def _dockerfile_with(dependencies, monkeypatch=None, **kwargs):
    package = Package(name="test_pkg")
    builder = Builder(package=package, dependencies=dependencies, target_device="x86_64")
    return builder.generate_dockerfile(**kwargs)


def test_batched_pip_specs_produce_a_single_install(monkeypatch):
    """Every `pip:` requirement lands in one install so pip resolves them together.

    Separate installs each solve in isolation and overwrite each other's
    versions while still exiting 0, which produces a green build and a broken
    image.
    """
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(name="python3-numpy", pip=["numpy"]),
        Dependency(name="python3-flask", pip=["flask>=3"]),
        Dependency(name="tqdm", pip=["tqdm"]),
    ]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    install_lines = [
        line for line in dockerfile.splitlines()
        if "pip install" in line and "/opt/airfield" not in line and "--upgrade pip" not in line
    ]
    # One install plus its no-break-system-packages retry, nothing per-dependency.
    assert len(install_lines) == 2
    assert "numpy 'flask>=3' tqdm" in install_lines[0]


def test_pip_specs_are_shell_quoted(monkeypatch):
    """Version constraints contain < and >, which an unquoted shell would redirect."""
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [Dependency(name="pinned", pip=["numpy<2", "scipy>=1.11"])]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    assert "'numpy<2'" in dockerfile
    assert "'scipy>=1.11'" in dockerfile


def test_batched_pip_specs_are_deduped_and_ordered(monkeypatch):
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(name="a", pip=["numpy", "tqdm"]),
        Dependency(name="b", pip=["numpy", "flask"]),
    ]
    package = Package(name="test_pkg")
    builder = Builder(package=package, dependencies=deps, target_device="x86_64")

    assert builder._batched_pip_specs() == ["numpy", "tqdm", "flask"]


def test_raw_user_commands_still_work_alongside_batching(monkeypatch):
    """Manifests that must run their own pip command keep working, and run last.

    Airfield builds on third-party stacks whose manifests it does not control,
    so `user:`/`system:` can never stop being honored.
    """
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(name="python3-numpy", pip=["numpy"]),
        Dependency(name="torch", user=["python3 -m pip install torch --index-url https://x/cu121"]),
    ]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    batched = dockerfile.index("--break-system-packages numpy")
    escape_hatch = dockerfile.index("--index-url")
    # Deliberate custom-index installs get the last word over the generic resolve.
    assert batched < escape_hatch


def test_pip_check_brackets_the_dependency_installs(monkeypatch):
    """Baseline is recorded before any dependency install, verify after all of them."""
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(name="apt_dep", system=["apt-get update && apt-get install -y python3-scipy"]),
        Dependency(name="python3-numpy", pip=["numpy"]),
    ]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    baseline = dockerfile.index("airfield-pip-check.sh baseline")
    apt_install = dockerfile.index("python3-scipy")
    pip_install = dockerfile.index("--break-system-packages numpy")
    verify = dockerfile.index("airfield-pip-check.sh verify")

    assert baseline < apt_install < pip_install < verify
    assert "verify /opt/airfield-pip-baseline.txt strict" in dockerfile


@pytest.mark.parametrize(
    "value,expected",
    [("off", None), ("warn", "warn"), ("strict", "strict"), ("", "strict")],
)
def test_pip_check_mode_is_env_controlled(monkeypatch, value, expected):
    monkeypatch.setenv("AIRFIELD_PIP_CHECK", value)
    dockerfile = _dockerfile_with([], cache_mounts_enabled=False)

    if expected is None:
        assert "airfield-pip-check.sh" not in dockerfile
    else:
        assert f"verify /opt/airfield-pip-baseline.txt {expected}" in dockerfile


def test_pip_entries_reject_shell_commands():
    """The likely migration mistake is pasting the old command into `pip:`."""
    with pytest.raises(ValueError, match="not shell commands"):
        Dependency(name="bad", pip=["python3 -m pip install numpy"])

    # Real requirement specs, including ones with spaces, still load.
    assert Dependency(name="ok", pip=["numpy >= 1.24", "flask"]).pip == ["numpy >= 1.24", "flask"]


def test_batched_apt_produces_one_install_with_one_index_refresh(monkeypatch):
    """43 manifests each running `apt-get update` becomes one refresh, one install.

    Batching also means apt refuses an unsatisfiable set instead of resolving a
    conflict by removing a package an earlier manifest installed.
    """
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(name="rclcpp", apt=["ros-$ROS_DISTRO-rclcpp"]),
        Dependency(name="boost", apt=["libboost-dev", "libboost-system-dev"]),
        Dependency(name="gflags", apt=["libgflags-dev"]),
    ]
    package = Package(name="test_pkg", ros_distro="jazzy")
    builder = Builder(package=package, dependencies=deps, target_device="x86_64")
    dockerfile = builder.generate_dockerfile(cache_mounts_enabled=False)

    # One for the base image's own packages, one for every declared dependency.
    assert dockerfile.count("apt-get update") == 2
    assert (
        "ros-$ROS_DISTRO-rclcpp libboost-dev libboost-system-dev libgflags-dev"
        in dockerfile
    )


def test_apt_entries_allow_distro_variables_but_not_commands():
    """`ros-$ROS_DISTRO-foo` is how a manifest stays usable across distros."""
    dep = Dependency(name="ok", apt=["ros-$ROS_DISTRO-nav2-util", "ros-${ROS_DISTRO}-tf2", "libfoo-dev"])
    assert len(dep.apt) == 3

    with pytest.raises(ValueError, match="not shell commands"):
        Dependency(name="bad", apt=["apt-get update && apt-get install -y libfoo-dev"])


def test_apt_batch_runs_before_escape_hatch_system_commands(monkeypatch):
    """vnc installs its apt packages, then dpkg-installs a downloaded .deb."""
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [
        Dependency(
            name="vnc",
            apt=["wget", "libegl1"],
            system=["wget https://example/turbovnc.deb -O /tmp/t.deb && dpkg -i /tmp/t.deb"],
        ),
    ]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    assert dockerfile.index("wget libegl1") < dockerfile.index("dpkg -i")


def test_apt_batch_is_recorded_after_the_pip_baseline(monkeypatch):
    """apt installs Python packages too, so they must land after the baseline."""
    monkeypatch.delenv("AIRFIELD_PIP_CHECK", raising=False)
    deps = [Dependency(name="python3-scipy", apt=["python3-scipy"])]
    dockerfile = _dockerfile_with(deps, cache_mounts_enabled=False)

    assert dockerfile.index("pip-check.sh baseline") < dockerfile.index("python3-scipy")


# --- base image pull (pull_base_image / AIRFIELD_NO_PULL) -----------------

def _docker_build(mocker, capsys, package):
    """Run Builder.build with docker mocked out; return (cmd, printed output)."""
    mocker.patch("airfield.builder.is_arm_mac", return_value=False)
    mocker.patch("airfield.builder.subprocess.run").return_value.returncode = 0
    progress = mocker.patch("airfield.builder.run_build_with_progress")
    progress.return_value = mocker.Mock(returncode=0)
    capsys.readouterr()
    Builder(package=package, dependencies=[], target_device="arm64").build(context_dir=Path("."))
    return progress.call_args[1]["cmd"], capsys.readouterr().out


def _settings_line(out):
    return next(line for line in out.splitlines() if line.startswith("[airfield] build settings:"))


@pytest.mark.parametrize(
    "env,pull_base_image,expect_pull,expect_toggle",
    [
        # nothing set: default is to refresh the base image
        (None, None, True, "pull=always"),
        (None, True, True, "pull=always"),
        # the airfield.yaml setting alone is enough (the new, per-project way)
        (None, False, False, "pull=skipped (pull_base_image: false)"),
        # the env var keeps working exactly as before...
        ("1", None, False, "pull=skipped (AIRFIELD_NO_PULL=1)"),
        ("true", None, False, "pull=skipped (AIRFIELD_NO_PULL=true)"),
        ("yes", None, False, "pull=skipped (AIRFIELD_NO_PULL=yes)"),
        ("1", True, False, "pull=skipped (AIRFIELD_NO_PULL=1)"),
        # ...and can now force a pull as a one-off override of the setting
        ("0", False, True, "pull=always (AIRFIELD_NO_PULL=0)"),
        ("false", False, True, "pull=always (AIRFIELD_NO_PULL=false)"),
        # empty counts as unset
        ("", False, False, "pull=skipped (pull_base_image: false)"),
        ("  ", None, True, "pull=always"),
    ],
)
def test_base_image_pull_precedence(mocker, capsys, monkeypatch, env, pull_base_image, expect_pull, expect_toggle):
    if env is None:
        monkeypatch.delenv("AIRFIELD_NO_PULL", raising=False)
    else:
        monkeypatch.setenv("AIRFIELD_NO_PULL", env)
    cmd, out = _docker_build(mocker, capsys, Package(name="p", pull_base_image=pull_base_image))
    assert ("--pull" in cmd) is expect_pull
    assert expect_toggle in _settings_line(out)


def test_unrecognized_no_pull_value_warns_and_falls_through(mocker, capsys, monkeypatch):
    """A typo must not silently flip behavior: warn, then use airfield.yaml."""
    monkeypatch.setenv("AIRFIELD_NO_PULL", "maybe")
    cmd, out = _docker_build(mocker, capsys, Package(name="p", pull_base_image=False))
    assert "--pull" not in cmd
    assert "[WARN] Ignoring AIRFIELD_NO_PULL='maybe'" in out
    assert "pull=skipped (pull_base_image: false)" in _settings_line(out)

    monkeypatch.setenv("AIRFIELD_NO_PULL", "maybe")
    cmd, _ = _docker_build(mocker, capsys, Package(name="p"))
    assert "--pull" in cmd


def test_pull_flag_position_is_unchanged(mocker, capsys, monkeypatch):
    """--pull still sits right after --platform, ahead of the image name. (The
    UID/GID/USERNAME build args that used to follow it are gone: the image no
    longer contains the builder's account.)"""
    monkeypatch.delenv("AIRFIELD_NO_PULL", raising=False)
    cmd, _ = _docker_build(mocker, capsys, Package(name="p"))
    i = cmd.index("--pull")
    assert cmd[i - 2] == "--platform" and cmd[i + 1] == "-t"
    assert not any(arg.startswith(("UID=", "GID=", "USERNAME=")) for arg in cmd)


@pytest.mark.parametrize("cache_mounts", [True, False])
def test_airfield_cli_installs_into_isolated_venv_with_ignore_installed_fallback(cache_mounts):
    """Installing Airfield's CLI inside a venv prevents conflicts with
    Debian-managed packages (e.g. python3-typing-extensions on Ubuntu 24.04)."""
    dockerfile = _dockerfile_with([], cache_mounts_enabled=cache_mounts)

    assert "python3-venv" in dockerfile
    assert "python3 -m venv /opt/airfield/venv" in dockerfile
    assert "/opt/airfield/venv/bin/python -m pip install" in dockerfile
    assert "ln -sf /opt/airfield/venv/bin/airfield /usr/local/bin/airfield" in dockerfile
    assert "--ignore-installed /opt/airfield/project" in dockerfile


def test_builder_resolves_per_arch_base_image_and_pull_directly(mocker, capsys, monkeypatch):
    """Builder itself resolves mapping base_image and pull_base_image when
    instantiated directly without _apply_project_base_image_defaults."""
    monkeypatch.delenv("AIRFIELD_NO_PULL", raising=False)
    pkg = Package(
        name="p",
        ros_distro="jazzy",
        base_image={"arm64": "roboracer/l4t-jazzy:r39.2.1"},
        pull_base_image={"arm64": False},
    )
    arm_builder = Builder(package=pkg, dependencies=[], target_device="arm64")
    assert arm_builder.base_image == "roboracer/l4t-jazzy:r39.2.1"
    assert arm_builder._resolve_pull() == (False, "pull_base_image: false")

    x86_builder = Builder(package=pkg, dependencies=[], target_device="x86_64")
    assert x86_builder.base_image == "osrf/ros:jazzy-desktop"
    assert x86_builder._resolve_pull() == (True, "")
