import pytest
from pathlib import Path
from airfield.main import app
from airfield.models import Package

@pytest.fixture
def mock_package_context(mocker):
    pkg = Package(name="test_pkg")
    pkg.run = {"start": "echo 'starting'"}
    
    mocker.patch("airfield.cli.build.resolve_package_context", return_value=(Path("."), pkg, [], Path(".")))
    mocker.patch("airfield.cli.pkg_shell.resolve_package_context", return_value=(Path("."), pkg, [], Path(".")))
    mocker.patch("airfield.cli.pkg_run.resolve_package_context", return_value=(Path("."), pkg, [], Path(".")))
    mocker.patch("airfield.cli.pkg_cmd.resolve_package_context", return_value=(Path("."), pkg, [], Path(".")))
    mocker.patch("airfield.cli.run.resolve_package_context", return_value=(Path("."), pkg, [], Path(".")))
    
    mocker.patch("airfield.cli.build.build_package_image", return_value="test_image")
    mocker.patch("airfield.cli.pkg_shell.build_package_image", return_value="test_image")
    mocker.patch("airfield.cli.pkg_run.build_package_image", return_value="test_image")
    mocker.patch("airfield.cli.pkg_cmd.build_package_image", return_value="test_image")
    mocker.patch("airfield.cli.run.build_package_image", return_value="test_image")

    mocker.patch("airfield.cli.pkg_shell.docker_mount_args", return_value=[])
    mocker.patch("airfield.cli.pkg_run.docker_mount_args", return_value=[])
    mocker.patch("airfield.cli.pkg_cmd.docker_mount_args", return_value=[])
    mocker.patch("airfield.cli.run.docker_mount_args", return_value=[])

    mocker.patch("airfield.cli.pkg_shell.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.pkg_run.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.pkg_cmd.is_arm_mac", return_value=False)

    mocker.patch("airfield.cli.pkg_shell.gpu_runtime_args", return_value=[])
    mocker.patch("airfield.cli.pkg_run.gpu_runtime_args", return_value=[])
    mocker.patch("airfield.cli.pkg_cmd.gpu_runtime_args", return_value=[])
    mocker.patch("airfield.cli.run.gpu_runtime_args", return_value=[])

    mocker.patch("airfield.cli.pkg_shell.container_workdir", return_value="/work")
    mocker.patch("airfield.cli.pkg_run.container_workdir", return_value="/work")
    mocker.patch("airfield.cli.pkg_cmd.container_workdir", return_value="/work")
    mocker.patch("airfield.cli.run.container_workdir", return_value="/work")

    mocker.patch("airfield.cli.pkg_shell.in_airfield_container", return_value=False)
    mocker.patch("airfield.cli.pkg_run.in_airfield_container", return_value=False)
    mocker.patch("airfield.cli.pkg_cmd.in_airfield_container", return_value=False)

    return pkg


def test_package_build(cli_runner, mock_package_context):
    result = cli_runner.invoke(app, ["package", "build", "."])
    assert result.exit_code == 0
    assert "Build successful" in result.output

def test_package_shell(cli_runner, mock_package_context, mock_docker):
    mock_docker.return_value.returncode = 0
    result = cli_runner.invoke(app, ["package", "shell", "."])

    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[0] == "docker"
    assert "/bin/bash" in called_args

def test_package_run(cli_runner, mock_package_context, mock_docker):
    mock_docker.return_value.returncode = 0
    result = cli_runner.invoke(app, ["package", "run", ".", "start"])
    
    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-3:] == ["/bin/bash", "-lc", "echo 'starting'"]


def test_package_run_docker_keeps_stdin_open(cli_runner, mock_package_context, mock_docker, mocker):
    mock_docker.return_value.returncode = 0
    mocker.patch("shutil.which", return_value="/usr/bin/docker")
    result = cli_runner.invoke(app, ["package", "run", ".", "start", "--execution", "container"])

    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[:4] == ["docker", "run", "-i", "--rm"]
    assert "-t" not in called_args
    assert "-it" not in called_args
    assert called_args[-3:] == ["/bin/bash", "-lc", "echo 'starting'"]

def test_project_run(cli_runner, mock_package_context, mock_docker):
    mock_docker.return_value.returncode = 0
    result = cli_runner.invoke(app, ["project", "run", "."])
    
    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-2:] == ["/bin/bash", "-l"]
    assert "No 'default' run command defined" in result.output

def test_project_run_with_default_command(cli_runner, mock_package_context, mock_docker):
    # mock_package_context provides a package with pkg.run = {"start": "echo 'starting'"}
    # Let's set a 'default' command
    mock_package_context.run["default"] = "echo 'starting default'"
    mock_docker.return_value.returncode = 0
    result = cli_runner.invoke(app, ["project", "run", "."])
    
    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-2:] == ["-lc", "echo 'starting default'"]

def test_package_shell_implicit(cli_runner, mock_package_context, mock_docker, mocker):
    mock_docker.return_value.returncode = 0
    mocker.patch("airfield.cli.pkg_shell.in_airfield_container", return_value=False)
    mocker.patch("airfield.config.find_package_root", return_value=Path("."))
    result = cli_runner.invoke(app, ["package", "shell"])

    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[0] == "docker"
    assert "/bin/bash" in called_args

def test_package_run_implicit(cli_runner, mock_package_context, mock_docker, mocker):
    mock_docker.return_value.returncode = 0
    
    # Mock find_package_root and Package.load to make disambiguation succeed
    mock_dir = mocker.MagicMock(spec=Path)
    mock_dir.__truediv__.return_value = mock_dir
    mock_dir.exists.return_value = True
    mocker.patch("airfield.config.find_package_root", return_value=mock_dir)
    mocker.patch("airfield.models.Package.load", return_value=mock_package_context)

    result = cli_runner.invoke(app, ["package", "run", "start"])
    
    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-3:] == ["/bin/bash", "-lc", "echo 'starting'"]

def test_package_cmd_implicit(cli_runner, mock_package_context, mock_docker, mocker):
    mock_docker.return_value.returncode = 0
    
    # Mock find_package_root to trigger disambiguation check
    mock_dir = mocker.MagicMock(spec=Path)
    mock_dir.__truediv__.return_value = mock_dir
    mock_dir.exists.return_value = False # make it look like "echo" isn't a package
    mocker.patch("airfield.config.find_package_root", return_value=mock_dir)
    mocker.patch("airfield.config.find_project_root", return_value=None)

    mocker.patch("airfield.cli.pkg_cmd.resolve_package_context", return_value=(Path("."), mock_package_context, [], Path(".")))

    result = cli_runner.invoke(app, ["package", "cmd", "--", "echo", "hello"])

    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-3:] == ["/bin/bash", "-lc", "echo hello"]
    assert "-i" in called_args
    assert "-t" not in called_args
    assert "-it" not in called_args


def _make_project_with_package(tmp_path, *, project_base=None, package_base=None,
                               project_pull=None, package_pull=None):
    proj = "kind: project\nname: proj\n"
    if project_base:
        proj += f"base_image: {project_base}\n"
    if project_pull is not None:
        proj += f"pull_base_image: {project_pull}\n"
    (tmp_path / "airfield.yaml").write_text(proj, encoding="utf-8")
    pkg_dir = tmp_path / "packages" / "p"
    pkg_dir.mkdir(parents=True)
    pkgcfg = "kind: package\nname: p\n"
    if package_base:
        pkgcfg += f"base_image: {package_base}\n"
    if package_pull is not None:
        pkgcfg += f"pull_base_image: {package_pull}\n"
    (pkg_dir / "airfield.yaml").write_text(pkgcfg, encoding="utf-8")
    return pkg_dir


def test_project_default_base_image_inherited(tmp_path):
    """A package without base_image inherits the project-level default."""
    from airfield.cli.package_exec import _apply_project_base_image_defaults
    pkg_dir = _make_project_with_package(tmp_path, project_base="my/base:1")
    pkg = Package(name="p")
    assert pkg.base_image is None
    _apply_project_base_image_defaults(pkg, pkg_dir)
    assert pkg.base_image == "my/base:1"


def test_project_default_base_image_does_not_override_explicit(tmp_path):
    """An explicit per-package base_image wins over the project default."""
    from airfield.cli.package_exec import _apply_project_base_image_defaults
    pkg_dir = _make_project_with_package(tmp_path, project_base="my/base:1")
    pkg = Package(name="p", base_image="explicit/base:2")
    _apply_project_base_image_defaults(pkg, pkg_dir)
    assert pkg.base_image == "explicit/base:2"


def test_project_default_base_image_absent_leaves_none(tmp_path):
    """No project default and no package value -> base_image stays None (ROS/ubuntu fallback)."""
    from airfield.cli.package_exec import _apply_project_base_image_defaults
    pkg_dir = _make_project_with_package(tmp_path, project_base=None)
    pkg = Package(name="p")
    _apply_project_base_image_defaults(pkg, pkg_dir)
    assert pkg.base_image is None


# --- pull_base_image ------------------------------------------------------

def _load_with_defaults(pkg_dir):
    from airfield.cli.package_exec import _apply_project_base_image_defaults
    pkg = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg, pkg_dir)
    return pkg


def test_pull_base_image_unset_everywhere_stays_none(tmp_path):
    """Neither file mentions it -> None, which the builder treats as 'pull'."""
    pkg = _load_with_defaults(_make_project_with_package(tmp_path, project_base="local/base:1"))
    assert pkg.pull_base_image is None


def test_project_pull_base_image_inherited_with_project_base(tmp_path):
    """The roboracer case: project base is local-only, packages inherit both."""
    pkg = _load_with_defaults(
        _make_project_with_package(tmp_path, project_base="local/base:1", project_pull="false")
    )
    assert pkg.base_image == "local/base:1"
    assert pkg.pull_base_image is False


def test_project_pull_base_image_not_inherited_by_package_with_own_base(tmp_path):
    """A package naming its own (registry) image must keep pulling it, even
    though the project's own base is local-only."""
    pkg = _load_with_defaults(
        _make_project_with_package(
            tmp_path, project_base="local/base:1", project_pull="false", package_base="ros:jazzy-ros-base"
        )
    )
    assert pkg.base_image == "ros:jazzy-ros-base"
    assert pkg.pull_base_image is None


def test_package_with_own_local_base_can_opt_out_itself(tmp_path):
    pkg = _load_with_defaults(
        _make_project_with_package(tmp_path, package_base="my/local:2", package_pull="false")
    )
    assert pkg.pull_base_image is False


@pytest.mark.parametrize("package_pull,expected", [("true", True), ("false", False)])
def test_package_pull_base_image_wins_over_project(tmp_path, package_pull, expected):
    pkg = _load_with_defaults(
        _make_project_with_package(
            tmp_path, project_base="local/base:1",
            project_pull="false" if expected else "true", package_pull=package_pull,
        )
    )
    assert pkg.pull_base_image is expected


def test_project_pull_base_image_applies_to_default_image_packages(tmp_path):
    """No project base_image: the setting still covers packages that fall
    back to airfield's default image (e.g. an offline site)."""
    pkg = _load_with_defaults(_make_project_with_package(tmp_path, project_pull="false"))
    assert pkg.base_image is None
    assert pkg.pull_base_image is False


@pytest.mark.parametrize("written,expected", [("false", False), ("no", False), ('"false"', False), ("true", True)])
def test_pull_base_image_accepts_yaml_and_quoted_spellings(tmp_path, written, expected):
    pkg = _load_with_defaults(
        _make_project_with_package(tmp_path, project_base="local/base:1", project_pull=written)
    )
    assert pkg.pull_base_image is expected


def test_invalid_project_pull_base_image_is_a_clear_error(tmp_path):
    import typer
    pkg_dir = _make_project_with_package(tmp_path, project_base="local/base:1", project_pull="maybe")
    with pytest.raises(typer.BadParameter, match="pull_base_image .* must be true or false"):
        _load_with_defaults(pkg_dir)


def test_invalid_package_pull_base_image_is_rejected(tmp_path):
    from pydantic import ValidationError
    pkg_dir = _make_project_with_package(tmp_path, package_pull="maybe")
    with pytest.raises(ValidationError):
        Package.load(pkg_dir / "airfield.yaml")


def test_build_package_image_skips_pull_for_project_local_base(tmp_path, mocker, monkeypatch):
    """End to end through build_package_image: project says pull_base_image:
    false -> the docker build command has no --pull, with no env var set."""
    from airfield.cli.package_exec import build_package_image
    monkeypatch.delenv("AIRFIELD_NO_PULL", raising=False)
    mocker.patch("airfield.builder.is_arm_mac", return_value=False)
    mocker.patch("airfield.builder.subprocess.run").return_value.returncode = 0
    progress = mocker.patch("airfield.builder.run_build_with_progress")
    progress.return_value = mocker.Mock(returncode=0)
    mocker.patch("airfield.cli.package_exec._validate_and_configure_host_dependencies")

    pkg_dir = _make_project_with_package(tmp_path, project_base="local/base:1", project_pull="false")
    build_package_image(pkg_dir, Package.load(pkg_dir / "airfield.yaml"), [], target_device="arm64")
    cmd = progress.call_args[1]["cmd"]
    assert "--pull" not in cmd

    other = tmp_path / "other"
    other.mkdir()
    pkg_dir = _make_project_with_package(other, project_base="ros:jazzy-ros-base")
    build_package_image(pkg_dir, Package.load(pkg_dir / "airfield.yaml"), [], target_device="arm64")
    assert "--pull" in progress.call_args[1]["cmd"]


# --- per-architecture base_image / pull_base_image ------------------------

def _write_arch_project(tmp_path, proj_yaml: str, pkg_yaml: str = "kind: package\nname: p\nros_distro: jazzy\n"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "airfield.yaml").write_text(proj_yaml, encoding="utf-8")
    pkg_dir = tmp_path / "packages" / "p"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "airfield.yaml").write_text(pkg_yaml, encoding="utf-8")
    return pkg_dir


@pytest.mark.parametrize("arch,expected_base,expected_pull", [
    ("arm64", "roboracer/l4t-jazzy:r39.2.1", False),
    ("aarch64", "roboracer/l4t-jazzy:r39.2.1", False),
    ("x86_64", None, None),
    ("amd64", None, None),
])
def test_project_per_arch_base_image_and_pull(tmp_path, arch, expected_base, expected_pull):
    """The multi-arch roboracer case: pin the Jetson L4T base only on arm64 so
    x86_64 lab machines automatically fall back to the ROS distro default."""
    from airfield.cli.package_exec import _apply_project_base_image_defaults

    pkg_dir = _write_arch_project(
        tmp_path,
        (
            "kind: project\n"
            "name: roboracer_ws\n"
            "ros_distro: jazzy\n"
            "base_image:\n"
            "  arm64: roboracer/l4t-jazzy:r39.2.1\n"
            "pull_base_image:\n"
            "  arm64: false\n"
        ),
    )
    pkg = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg, pkg_dir, target_device=arch)
    assert pkg.base_image == expected_base
    assert pkg.pull_base_image is expected_pull


def test_project_per_arch_base_image_with_default_fallback(tmp_path):
    from airfield.cli.package_exec import _apply_project_base_image_defaults

    pkg_dir = _write_arch_project(
        tmp_path,
        (
            "kind: project\n"
            "name: proj\n"
            "base_image:\n"
            "  arm64: custom/jetson:1\n"
            "  default: custom/generic:1\n"
            "pull_base_image:\n"
            "  arm64: false\n"
            "  default: true\n"
        ),
    )
    pkg_arm = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg_arm, pkg_dir, target_device="arm64")
    assert pkg_arm.base_image == "custom/jetson:1"
    assert pkg_arm.pull_base_image is False

    pkg_x86 = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg_x86, pkg_dir, target_device="x86_64")
    assert pkg_x86.base_image == "custom/generic:1"
    assert pkg_x86.pull_base_image is True


def test_package_per_arch_base_image_overrides_only_listed_arch(tmp_path):
    """A package that overrides base_image for x86_64 still inherits the
    project's arm64 base_image and pull_base_image when built on arm64."""
    from airfield.cli.package_exec import _apply_project_base_image_defaults

    pkg_dir = _write_arch_project(
        tmp_path,
        (
            "kind: project\n"
            "name: proj\n"
            "base_image:\n"
            "  arm64: roboracer/l4t-jazzy:r39.2.1\n"
            "pull_base_image:\n"
            "  arm64: false\n"
        ),
        (
            "kind: package\n"
            "name: p\n"
            "ros_distro: jazzy\n"
            "base_image:\n"
            "  x86_64: nvidia/cuda:12.4-base-ubuntu24.04\n"
        ),
    )
    pkg_x86 = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg_x86, pkg_dir, target_device="x86_64")
    assert pkg_x86.base_image == "nvidia/cuda:12.4-base-ubuntu24.04"
    assert pkg_x86.pull_base_image is None

    pkg_arm = Package.load(pkg_dir / "airfield.yaml")
    _apply_project_base_image_defaults(pkg_arm, pkg_dir, target_device="arm64")
    assert pkg_arm.base_image == "roboracer/l4t-jazzy:r39.2.1"
    assert pkg_arm.pull_base_image is False


def test_invalid_per_arch_base_image_keys_rejected(tmp_path):
    import typer
    from pydantic import ValidationError
    from airfield.cli.package_exec import _apply_project_base_image_defaults

    pkg_dir = _write_arch_project(
        tmp_path / "bad_proj",
        "kind: project\nname: proj\nbase_image:\n  arm65: foo:1\n",
    )
    with pytest.raises(typer.BadParameter, match="unknown architecture key"):
        _apply_project_base_image_defaults(Package.load(pkg_dir / "airfield.yaml"), pkg_dir, target_device="arm64")

    pkg_dir2 = _write_arch_project(
        tmp_path / "dup_pkg",
        "kind: project\nname: proj\n",
        "kind: package\nname: p\nbase_image:\n  arm64: a:1\n  aarch64: b:2\n",
    )
    with pytest.raises(ValidationError, match="more than once"):
        Package.load(pkg_dir2 / "airfield.yaml")


def test_build_package_image_resolves_per_arch_base_end_to_end(tmp_path, mocker, monkeypatch, capsys):
    """End-to-end: same project builds with roboracer/l4t-jazzy (no --pull) on
    arm64 and osrf/ros:jazzy-desktop (with --pull) on x86_64."""
    from airfield.cli.package_exec import build_package_image

    monkeypatch.delenv("AIRFIELD_NO_PULL", raising=False)
    mocker.patch("airfield.builder.is_arm_mac", return_value=False)
    mocker.patch("airfield.builder.subprocess.run").return_value.returncode = 0
    progress = mocker.patch("airfield.builder.run_build_with_progress")
    progress.return_value = mocker.Mock(returncode=0)
    mocker.patch("airfield.cli.package_exec._validate_and_configure_host_dependencies")

    pkg_dir = _write_arch_project(
        tmp_path,
        (
            "kind: project\n"
            "name: roboracer_ws\n"
            "ros_distro: jazzy\n"
            "base_image:\n"
            "  arm64: roboracer/l4t-jazzy:r39.2.1\n"
            "pull_base_image:\n"
            "  arm64: false\n"
        ),
    )

    arm_pkg = Package.load(pkg_dir / "airfield.yaml")
    build_package_image(pkg_dir, arm_pkg, [], target_device="arm64")
    arm_cmd = progress.call_args[1]["cmd"]
    arm_out = capsys.readouterr().out
    assert arm_pkg.base_image == "roboracer/l4t-jazzy:r39.2.1"
    assert "--pull" not in arm_cmd
    assert "base_image=roboracer/l4t-jazzy:r39.2.1" in arm_out

    x86_pkg = Package.load(pkg_dir / "airfield.yaml")
    build_package_image(pkg_dir, x86_pkg, [], target_device="x86_64")
    x86_cmd = progress.call_args[1]["cmd"]
    x86_out = capsys.readouterr().out
    assert x86_pkg.base_image is None
    assert "--pull" in x86_cmd
    assert "base_image=osrf/ros:jazzy-desktop" in x86_out


def test_run_container_foreground_stops_container_on_sighup(mocker):
    """SIGHUP (tmux kill-server / terminal close) must docker-stop the named
    container instead of orphaning it."""
    import os
    import signal
    from airfield.cli.package_exec import run_container_foreground

    stop_calls = []

    def fake_run(cmd, **kwargs):
        stop_calls.append(cmd)
        return mocker.Mock(returncode=0)

    mocker.patch("airfield.cli.package_exec.subprocess.run", side_effect=fake_run)
    # Teardown waits a beat after the graceful SIGINT for driver cleanup; don't
    # actually sleep in the test.
    mocker.patch("airfield.cli.package_exec.time.sleep")

    proc = mocker.Mock()

    def wait_side_effect():
        if not stop_calls:
            # Simulate tmux kill-server while blocked on the docker client.
            os.kill(os.getpid(), signal.SIGHUP)
        return 137

    proc.wait.side_effect = wait_side_effect
    mocker.patch("airfield.cli.package_exec.subprocess.Popen", return_value=proc)

    rc = run_container_foreground(["docker", "run", "--rm", "img", "true"])

    assert rc == 137
    assert stop_calls, "SIGHUP did not trigger a teardown"
    # Must docker-stop the named container instead of orphaning it...
    stops = [c for c in stop_calls if c[:2] == ["docker", "stop"]]
    assert stops, "SIGHUP did not trigger a docker stop"
    assert stops[0][-1].startswith("airfield-run-")
    # ...but first SIGINT the in-container workload (docker exec) so hardware
    # drivers -- e.g. the RPLIDAR motor -- shut down cleanly before the kill.
    execs = [i for i, c in enumerate(stop_calls) if c[:2] == ["docker", "exec"]]
    assert execs, "no graceful SIGINT (docker exec) issued before stop"
    assert execs[0] < stop_calls.index(stops[0]), "graceful SIGINT must precede docker stop"
    # handler must be restored on exit
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_DFL


def test_run_container_foreground_respects_ignored_sighup(mocker):
    """If SIGHUP is inherited as SIG_IGN (nohup), airfield must not override it."""
    import signal
    from airfield.cli.package_exec import run_container_foreground

    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        seen = {}
        proc = mocker.Mock()

        def wait_side_effect():
            seen["handler"] = signal.getsignal(signal.SIGHUP)
            return 0

        proc.wait.side_effect = wait_side_effect
        mocker.patch("airfield.cli.package_exec.subprocess.Popen", return_value=proc)
        mocker.patch("airfield.cli.package_exec.subprocess.run")

        rc = run_container_foreground(["docker", "run", "--rm", "img", "true"])

        assert rc == 0
        assert seen["handler"] is signal.SIG_IGN
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, previous)


def test_package_cmd_wraps_ros_package_with_entry(cli_runner, mock_package_context, mock_docker):
    """ROS packages route through the in-container build-if-needed entry script."""
    mock_package_context.ros_distro = "jazzy"
    mock_docker.return_value.returncode = 0
    result = cli_runner.invoke(app, ["package", "cmd", ".", "--", "ros2", "run", "x", "y"])
    assert result.exit_code == 0
    called_args = mock_docker.call_args[0][0]
    assert called_args[-2:] == ["/opt/airfield-entry.sh", "ros2 run x y"]
    i = called_args.index("AIRFIELD_BUILD_PKG=test_pkg")
    assert called_args[i - 1] == "-e"


class TestGpuRuntimeArgs:
    """Jetson GPU/camera passthrough is always-on; elsewhere it is opt-in via
    TORCH_INSTALL_TARGET=gpu. Plans must run identically on a fresh checkout,
    so basic Jetson hardware access cannot hinge on a torch env var."""

    def _clear_torch_env(self, monkeypatch):
        for var in (
            "AIRFIELD_TORCH_INSTALL_TARGET",
            "TORCH_INSTALL_TARGET",
            "AIRFIELD_NVIDIA_DRIVER_CAPABILITIES",
            "NVIDIA_DRIVER_CAPABILITIES",
            "NVIDIA_VISIBLE_DEVICES",
        ):
            monkeypatch.delenv(var, raising=False)

    def test_non_jetson_without_env_returns_nothing(self, mocker, monkeypatch):
        from airfield.cli import package_exec
        self._clear_torch_env(monkeypatch)
        mocker.patch("airfield.cli.package_exec._is_jetson", return_value=False)
        assert package_exec.gpu_runtime_args() == []

    def test_jetson_enables_gpu_without_any_env(self, mocker, monkeypatch):
        from airfield.cli import package_exec
        self._clear_torch_env(monkeypatch)
        mocker.patch("airfield.cli.package_exec._is_jetson", return_value=True)
        mocker.patch(
            "airfield.cli.package_exec._container_engine_alias",
            return_value="docker",
        )
        args = package_exec.gpu_runtime_args()
        assert "--runtime" in args
        assert "nvidia" in args
        assert "NVIDIA_DRIVER_CAPABILITIES=all" in args
        assert "NVIDIA_VISIBLE_DEVICES=all" in args

    def test_non_jetson_gpu_env_opts_in(self, mocker, monkeypatch):
        from airfield.cli import package_exec
        self._clear_torch_env(monkeypatch)
        monkeypatch.setenv("TORCH_INSTALL_TARGET", "gpu")
        mocker.patch("airfield.cli.package_exec._is_jetson", return_value=False)
        mocker.patch("airfield.cli.package_exec._docker_has_nvidia_runtime", return_value=False)
        mocker.patch(
            "airfield.cli.package_exec._container_engine_alias",
            return_value="docker",
        )
        args = package_exec.gpu_runtime_args()
        assert "--gpus" in args
        assert "all" in args
        assert "NVIDIA_DRIVER_CAPABILITIES=graphics,compute,utility" in args
        assert "NVIDIA_VISIBLE_DEVICES=all" in args

    def test_non_jetson_prefers_nvidia_runtime_when_registered(self, mocker, monkeypatch):
        from airfield.cli import package_exec
        self._clear_torch_env(monkeypatch)
        monkeypatch.setenv("TORCH_INSTALL_TARGET", "gpu")
        mocker.patch("airfield.cli.package_exec._is_jetson", return_value=False)
        mocker.patch("airfield.cli.package_exec._docker_has_nvidia_runtime", return_value=True)
        mocker.patch(
            "airfield.cli.package_exec._container_engine_alias",
            return_value="docker",
        )
        args = package_exec.gpu_runtime_args()
        assert "--runtime" in args
        assert "nvidia" in args
        assert "--gpus" not in args
        assert "NVIDIA_DRIVER_CAPABILITIES=graphics,compute,utility" in args
        assert "NVIDIA_VISIBLE_DEVICES=all" in args

    def test_nvidia_driver_capabilities_and_visible_devices_env_overrides(self, mocker, monkeypatch):
        from airfield.cli import package_exec
        self._clear_torch_env(monkeypatch)
        monkeypatch.setenv("TORCH_INSTALL_TARGET", "gpu")
        monkeypatch.setenv("NVIDIA_DRIVER_CAPABILITIES", "compute,utility")
        monkeypatch.setenv("NVIDIA_VISIBLE_DEVICES", "0,1")
        mocker.patch("airfield.cli.package_exec._is_jetson", return_value=False)
        mocker.patch("airfield.cli.package_exec._docker_has_nvidia_runtime", return_value=True)
        mocker.patch(
            "airfield.cli.package_exec._container_engine_alias",
            return_value="docker",
        )
        args = package_exec.gpu_runtime_args()
        assert "NVIDIA_DRIVER_CAPABILITIES=compute,utility" in args
        assert "NVIDIA_VISIBLE_DEVICES=0,1" in args

        monkeypatch.setenv("AIRFIELD_NVIDIA_DRIVER_CAPABILITIES", "all")
        args = package_exec.gpu_runtime_args()
        assert "NVIDIA_DRIVER_CAPABILITIES=all" in args

    def test_docker_has_nvidia_runtime_parsing(self, mocker):
        import subprocess
        from airfield.cli import package_exec

        mock_run = mocker.patch("airfield.cli.package_exec.subprocess.run")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='{"runc": {}, "nvidia": {"path": "nvidia-container-runtime"}}\n', stderr=""
        )
        assert package_exec._docker_has_nvidia_runtime() is True

        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='{"runc": {}}\n', stderr=""
        )
        assert package_exec._docker_has_nvidia_runtime() is False

        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="docker daemon unavailable"
        )
        assert package_exec._docker_has_nvidia_runtime() is False

        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="not-json", stderr=""
        )
        assert package_exec._docker_has_nvidia_runtime() is False

        mock_run.side_effect = OSError("docker not found")
        assert package_exec._docker_has_nvidia_runtime() is False


def test_configured_file_mounts_are_allowed(temp_workspace):
    """.air `mounts:` entries that are files (e.g. ~/.bash_history) mount
    fine with docker -v; only nonexistent paths are skipped."""
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    file_mount = temp_workspace / "history.txt"
    file_mount.write_text("x", encoding="utf-8")
    missing = temp_workspace / "does_not_exist"
    (pkg_dir / ".air").write_text(f"mounts:\n  - {file_mount}\n  - {missing}\n", encoding="utf-8")

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")
    joined = " ".join(args)
    assert f"{file_mount}:{file_mount}" in joined
    assert str(missing) not in joined


def test_air_mount_expands_env_vars_and_uid(temp_workspace, monkeypatch):
    """.air paths may reference env vars and $UID, so one documented snippet
    works on every machine -- e.g. gdm's cookie lives under /run/user/<uid>,
    which differs per host. $UID is a shell variable that is never exported, so
    it must resolve even though it is absent from os.environ."""
    import os
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()

    uid_dir = temp_workspace / "run" / str(os.getuid()) / "gdm"
    uid_dir.mkdir(parents=True)
    monkeypatch.setenv("AIRFIELD_TEST_ROOT", str(temp_workspace))

    (pkg_dir / ".air").write_text(
        "mounts:\n  - $AIRFIELD_TEST_ROOT/run/$UID/gdm\n", encoding="utf-8"
    )

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")
    joined = " ".join(args)
    # resolved to the real uid path (so it is not skipped as "does not exist")
    assert f"{uid_dir}:{uid_dir}" in joined
    assert "$UID" not in joined


# --- peer-source mounts: independent of CWD and of the host's architecture ----

@pytest.fixture
def project_with_peer(tmp_path, mocker, monkeypatch):
    """A project whose `main` package depends on a peer package built from source.

    Deliberately laid out on disk (rather than mocking find_project_root) so the
    tests can move the CWD around and observe how the root is resolved.
    """
    mocker.patch("airfield.config.packages_repo_root", return_value=tmp_path / "no_global_repo")

    proj = tmp_path / "proj"
    (proj / "packages" / "main" / "src").mkdir(parents=True)
    (proj / "packages" / "peer" / "src").mkdir(parents=True)
    (proj / "airfield.yaml").write_text("kind: project\nname: proj\n", encoding="utf-8")
    (proj / "packages" / "main" / "airfield.yaml").write_text(
        "name: main\nsource_path: src\ndependencies:\n  - peer\n", encoding="utf-8"
    )
    (proj / "packages" / "peer" / "airfield.yaml").write_text(
        "name: peer\nsource_path: src\n", encoding="utf-8"
    )

    # Every test here runs from OUTSIDE the project tree.
    monkeypatch.chdir(tmp_path)
    return proj


def test_peer_mounts_resolve_from_outside_the_project(project_with_peer):
    """docker_mount_args() anchors the project root on the package, not the CWD,
    so peer sources still mount when it is invoked from elsewhere."""
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = project_with_peer / "packages" / "main"
    args = docker_mount_args(pkg_dir, Package.load(pkg_dir / "airfield.yaml"), pkg_dir / "src", "x86_64")

    assert str(project_with_peer / "packages" / "peer" / "src") in " ".join(args)


def test_peer_mounts_follow_target_device_not_host_arch(project_with_peer):
    """A dep with a manifest is apt-installed and must NOT be mounted from source.
    Which manifests count depends on --target-device, so the same package resolves
    differently per target regardless of the architecture the CLI runs on."""
    from airfield.cli.package_exec import docker_mount_args

    deps = project_with_peer / "dependencies" / "arm64"
    deps.mkdir(parents=True)
    (deps / "peer.yaml").write_text("name: peer\nversion: 1.0.0\nsystem: []\nuser: []\n", encoding="utf-8")

    pkg_dir = project_with_peer / "packages" / "main"
    pkg = Package.load(pkg_dir / "airfield.yaml")
    peer_src = str(project_with_peer / "packages" / "peer" / "src")

    arm = docker_mount_args(pkg_dir, pkg, pkg_dir / "src", "arm64")
    x86 = docker_mount_args(pkg_dir, pkg, pkg_dir / "src", "x86_64")

    assert peer_src not in " ".join(arm), "arm64 manifest exists: peer is installed, not built"
    assert peer_src in " ".join(x86), "no x86_64 manifest: peer must be built from source"


def test_resolve_package_context_anchors_project_on_the_package(project_with_peer):
    """Given a package path from outside any project, dependency resolution finds
    the project the package lives in -- otherwise its peer deps look like missing
    manifests and the command aborts."""
    from airfield.cli.package_exec import resolve_package_context

    pkg_dir, pkg, deps, source_root = resolve_package_context(
        str(project_with_peer / "packages" / "main"), target_device="x86_64"
    )

    assert pkg.name == "main"
    assert deps == [], "peer is built from source, so it contributes no dependency manifest"
    assert source_root == project_with_peer / "packages" / "main" / "src"


# --- shared colcon workspace: build/install/log survive the --rm container ---
#
# The tests below that use a bare `pkg_dir` model a package with no project
# around it, which is the $HOME/workspace fallback. Project scoping (the
# default) is covered separately at the end of this section.

@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """Isolate $HOME so workspace mounts resolve under tmp_path rather than
    creating directories in the developer's real home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("AIRFIELD_WORKSPACE", raising=False)
    return home


def _mount_targets(args):
    """Container-side destinations from a `-v host:container` argument list."""
    return [val.split(":", 1)[1] for flag, val in zip(args, args[1:]) if flag == "-v"]


def test_workspace_is_shared_without_any_air_config(temp_workspace, fake_home):
    """The fresh-clone case: no .air anywhere. Core must still persist
    build/install/log. Otherwise the workspace dies with the --rm container, so
    every pane recompiles AND the entry script's build lock
    (log/.airfield_build.lock) is private to each container -- panes then all
    compile concurrently, which OOM-reboots a memory-lean host."""
    from airfield.cli.package_exec import container_home, docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    assert not (pkg_dir / ".air").exists(), "fixture must model a clone with no local config"

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")
    joined = " ".join(args)
    for name in ("build", "install", "log"):
        assert f"{fake_home}/workspace/{name}:{container_home()}/workspace/{name}" in joined


def test_workspace_dirs_are_created_when_missing(temp_workspace, fake_home):
    """Docker creates a missing -v source itself, but as root -- which leaves the
    container's non-root user unable to write into its own workspace."""
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    assert not (fake_home / "workspace").exists()

    docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")

    for name in ("build", "install", "log"):
        assert (fake_home / "workspace" / name).is_dir()


def test_air_listing_workspace_does_not_duplicate_the_mount(temp_workspace, fake_home):
    """Machines set up before this moved into core still list the workspace dirs
    in .air. Two -v args on one destination make docker fail the whole run with
    "Duplicate mount point", so the pre-existing entry must collapse into one."""
    from airfield.cli.package_exec import container_home, docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    (pkg_dir / ".air").write_text(
        "mounts:\n  - ~/workspace/build\n  - ~/workspace/install\n  - ~/workspace/log\n",
        encoding="utf-8",
    )

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")
    targets = _mount_targets(args)

    assert len(targets) == len(set(targets)), f"duplicate mount destination in {targets}"
    for name in ("build", "install", "log"):
        assert targets.count(f"{container_home()}/workspace/{name}") == 1


def test_workspace_sharing_can_be_opted_out(temp_workspace, fake_home, monkeypatch):
    """AIRFIELD_WORKSPACE=none restores throwaway per-container workspaces, for
    hosts that want isolation over reuse."""
    from airfield.cli.package_exec import docker_mount_args

    monkeypatch.setenv("AIRFIELD_WORKSPACE", "none")
    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")

    assert "workspace/install" not in " ".join(args)
    assert not (fake_home / "workspace").exists(), "opted out: nothing created on the host"


def test_workspace_root_can_be_relocated(temp_workspace, fake_home, monkeypatch):
    """AIRFIELD_WORKSPACE=<path> repoints the host side, which is also how
    several projects can deliberately share one build tree."""
    from airfield.cli.package_exec import container_home, docker_mount_args

    alt = temp_workspace / "alt_ws"
    monkeypatch.setenv("AIRFIELD_WORKSPACE", str(alt))
    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()

    args = docker_mount_args(pkg_dir, Package(name="p"), pkg_dir, "x86_64")
    joined = " ".join(args)

    assert f"{alt}/install:{container_home()}/workspace/install" in joined
    assert f"{fake_home}/workspace" not in joined


def _project(root: Path, pkg_name: str) -> Path:
    """A minimal project containing one package, returning the package dir."""
    pkg_dir = root / "packages" / pkg_name
    (pkg_dir / "src").mkdir(parents=True)
    (root / "airfield.yaml").write_text(f"kind: project\nname: {root.name}\n", encoding="utf-8")
    (pkg_dir / "airfield.yaml").write_text(f"name: {pkg_name}\nsource_path: src\n", encoding="utf-8")
    return pkg_dir


def test_workspace_is_scoped_to_the_project(temp_workspace, fake_home):
    """The default root is <project>/.airfield/workspace, not a machine-wide
    directory. .airfield/ is already gitignored by `project init`, so build
    output stays out of version control without extra setup."""
    from airfield.cli.package_exec import container_home, docker_mount_args

    pkg_dir = _project(temp_workspace / "proj", "base_driver")

    args = docker_mount_args(pkg_dir, Package(name="base_driver"), pkg_dir / "src", "x86_64")
    joined = " ".join(args)

    ws = temp_workspace / "proj" / ".airfield" / "workspace"
    for name in ("build", "install", "log"):
        assert f"{ws}/{name}:{container_home()}/workspace/{name}" in joined
        assert (ws / name).is_dir()
    assert not (fake_home / "workspace").exists(), "must not fall back to $HOME inside a project"


def test_two_projects_do_not_share_a_workspace(temp_workspace, fake_home):
    """The bug this scoping prevents: two projects that both define a package
    called `base_driver` would otherwise resolve to one install/base_driver, and
    the second project's entry script would find the name already built, skip
    the build, and source the first project's binaries."""
    from airfield.cli.package_exec import docker_mount_args

    a = _project(temp_workspace / "proj_a", "base_driver")
    b = _project(temp_workspace / "proj_b", "base_driver")

    args_a = docker_mount_args(a, Package(name="base_driver"), a / "src", "x86_64")
    args_b = docker_mount_args(b, Package(name="base_driver"), b / "src", "x86_64")

    def install_source(args):
        return [v.split(":", 1)[0] for f, v in zip(args, args[1:])
                if f == "-v" and v.split(":", 1)[1].endswith("/workspace/install")]

    assert install_source(args_a) != install_source(args_b)
    assert install_source(args_a) == [str(temp_workspace / "proj_a" / ".airfield" / "workspace" / "install")]


def test_project_scoping_is_anchored_on_the_package_not_the_cwd(temp_workspace, fake_home, monkeypatch):
    """Panes run `airfield package cmd` from wherever tmux put them, so resolving
    the root from the CWD would give one package two different workspaces."""
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = _project(temp_workspace / "proj", "base_driver")
    outside = temp_workspace / "elsewhere"
    outside.mkdir()
    monkeypatch.chdir(outside)

    args = docker_mount_args(pkg_dir, Package(name="base_driver"), pkg_dir / "src", "x86_64")

    ws = temp_workspace / "proj" / ".airfield" / "workspace"
    assert f"{ws}/install" in " ".join(args)


def test_env_override_still_wins_inside_a_project(temp_workspace, fake_home, monkeypatch):
    """Opting out has to work in a project too, since that is where plans run."""
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = _project(temp_workspace / "proj", "base_driver")
    monkeypatch.setenv("AIRFIELD_WORKSPACE", "none")

    args = docker_mount_args(pkg_dir, Package(name="base_driver"), pkg_dir / "src", "x86_64")

    assert "workspace/install" not in " ".join(args)
    assert not (temp_workspace / "proj" / ".airfield").exists()


def test_device_directory_uses_bind_and_cgroup_rule_for_hotplug(temp_workspace, fake_home, mocker):
    """Directory devices (e.g. /dev/input) bind-mount with --device-cgroup-rule on
    Docker/Podman so hot-plugged devices appear without restarting the container."""
    import os
    import stat
    from types import SimpleNamespace
    from airfield.cli.package_exec import _hotplug_device_dir_majors, docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    dev_dir = temp_workspace / "dev_input"
    dev_dir.mkdir()
    (dev_dir / "js0").write_text("", encoding="utf-8")
    dev_file = temp_workspace / "ttyACM0"
    dev_file.write_text("", encoding="utf-8")

    # Verify _hotplug_device_dir_majors discovers character/block majors from device nodes
    real_lstat = os.lstat

    def fake_lstat(path, *args, **kwargs):
        if str(path) == str(dev_dir / "js0"):
            return SimpleNamespace(st_mode=stat.S_IFCHR | 0o664, st_rdev=os.makedev(13, 0))
        return real_lstat(path, *args, **kwargs)

    mocker.patch("airfield.cli.package_exec.os.lstat", side_effect=fake_lstat)
    assert _hotplug_device_dir_majors(dev_dir) == [("c", 13)]

    pkg = Package(name="p", devices=[str(dev_dir), str(dev_file)])
    for engine in ("docker", "podman"):
        mocker.patch("airfield.cli.package_exec._container_engine_alias", return_value=engine)
        args = docker_mount_args(pkg_dir, pkg, pkg_dir, "x86_64")

        pairs = list(zip(args, args[1:]))
        assert ("-v", f"{dev_dir}:{dev_dir}") in pairs
        assert ("--device-cgroup-rule", "c 13:* rmw") in pairs
        assert ("--device", str(dev_dir)) not in pairs
        assert ("--device", str(dev_file)) in pairs
        assert args.count("--device-cgroup-rule") == 1


def test_device_directory_deduplicates_with_air_mounts(temp_workspace, fake_home, mocker):
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    dev_dir = temp_workspace / "dev_input"
    dev_dir.mkdir()
    (pkg_dir / ".air").write_text(f"mounts:\n  - {dev_dir}\n", encoding="utf-8")

    mocker.patch("airfield.cli.package_exec._container_engine_alias", return_value="docker")
    mocker.patch("airfield.cli.package_exec._hotplug_device_dir_majors", return_value=[("c", 13)])

    args = docker_mount_args(pkg_dir, Package(name="p", devices=[str(dev_dir)]), pkg_dir, "x86_64")
    v_targets = [v for f, v in zip(args, args[1:]) if f == "-v" and v == f"{dev_dir}:{dev_dir}"]
    assert len(v_targets) == 1
    assert ("--device-cgroup-rule", "c 13:* rmw") in list(zip(args, args[1:]))


def test_device_directory_falls_back_to_device_flag_on_non_docker_engines(temp_workspace, fake_home, mocker):
    from airfield.cli.package_exec import docker_mount_args

    pkg_dir = temp_workspace / "pkg"
    pkg_dir.mkdir()
    dev_dir = temp_workspace / "dev_input"
    dev_dir.mkdir()

    pkg = Package(name="p", devices=[str(dev_dir)])
    for engine in ("apptainer", "container"):
        mocker.patch("airfield.cli.package_exec._container_engine_alias", return_value=engine)
        args = docker_mount_args(pkg_dir, pkg, pkg_dir, "x86_64")
        pairs = list(zip(args, args[1:]))
        assert ("--device", str(dev_dir)) in pairs
        assert "--device-cgroup-rule" not in args



def test_cpuset_runtime_args_excludes_isolated_cpus(tmp_path, monkeypatch, mocker):
    from airfield.cli.package_exec import cpuset_runtime_args
    from airfield.models import Package

    for k in ("AIRFIELD_CPUSET", "AIRFIELD_RESPECT_ISOLATED_CPUS"):
        monkeypatch.delenv(k, raising=False)
    mocker.patch("airfield.cli.package_exec.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.package_exec.is_apptainer_engine", return_value=False)
    mocker.patch("airfield.cli.package_exec._container_engine_alias", return_value="docker")

    sysfs = tmp_path / "cpu"
    sysfs.mkdir()
    (sysfs / "online").write_text("0-13\n", encoding="utf-8")
    (sysfs / "isolated").write_text("4-7\n", encoding="utf-8")

    assert cpuset_runtime_args(cpu_sysfs_dir=sysfs) == ["--cpuset-cpus", "0-3,8-13"]

    # Opt-out via env var
    monkeypatch.setenv("AIRFIELD_RESPECT_ISOLATED_CPUS", "0")
    assert cpuset_runtime_args(cpu_sysfs_dir=sysfs) == []
    monkeypatch.delenv("AIRFIELD_RESPECT_ISOLATED_CPUS")

    # Explicit override via AIRFIELD_CPUSET
    monkeypatch.setenv("AIRFIELD_CPUSET", "0-3")
    assert cpuset_runtime_args(cpu_sysfs_dir=sysfs) == ["--cpuset-cpus", "0-3"]
    monkeypatch.setenv("AIRFIELD_CPUSET", "off")
    assert cpuset_runtime_args(cpu_sysfs_dir=sysfs) == []
    monkeypatch.delenv("AIRFIELD_CPUSET")

    # Package-level cpuset_cpus override & opt-out
    assert cpuset_runtime_args(Package(name="p", cpuset_cpus="8-13"), cpu_sysfs_dir=sysfs) == ["--cpuset-cpus", "8-13"]
    assert cpuset_runtime_args(Package(name="p", cpuset_cpus="none"), cpu_sysfs_dir=sysfs) == []

    # Empty isolated file -> no flag emitted
    (sysfs / "isolated").write_text("\n", encoding="utf-8")
    assert cpuset_runtime_args(cpu_sysfs_dir=sysfs) == []


def test_fastdds_runtime_args_project_pkg_and_env(tmp_path, monkeypatch):
    from airfield.cli.package_exec import fastdds_runtime_args
    from airfield.models import Package

    monkeypatch.delenv("AIRFIELD_FASTDDS_PROFILE", raising=False)

    proj = tmp_path / "ws"
    (proj / "packages" / "demo").mkdir(parents=True)
    (proj / "config").mkdir()
    proj_xml = proj / "config" / "fastdds.xml"
    proj_xml.write_text("<profiles/>", encoding="utf-8")
    pkg_xml = proj / "packages" / "demo" / "pkg_fastdds.xml"
    pkg_xml.write_text("<profiles/>", encoding="utf-8")
    (proj / "airfield.yaml").write_text(
        "kind: project\nname: ws\nfastdds_profile: config/fastdds.xml\n",
        encoding="utf-8",
    )

    pkg_dir = proj / "packages" / "demo"
    mounts, envs = fastdds_runtime_args(pkg_dir, Package(name="demo", ros_distro="kilted"))
    assert mounts == ["-v", f"{proj_xml.resolve()}:/opt/airfield-fastdds.xml:ro"]
    assert envs == ["-e", "FASTDDS_DEFAULT_PROFILES_FILE=/opt/airfield-fastdds.xml"]

    # Package-level override beats project default
    mounts2, envs2 = fastdds_runtime_args(
        pkg_dir, Package(name="demo", ros_distro="kilted", fastdds_profile="pkg_fastdds.xml")
    )
    assert mounts2 == ["-v", f"{pkg_xml.resolve()}:/opt/airfield-fastdds.xml:ro"]
    assert envs2 == ["-e", "FASTDDS_DEFAULT_PROFILES_FILE=/opt/airfield-fastdds.xml"]

    # Env override to "off" disables
    monkeypatch.setenv("AIRFIELD_FASTDDS_PROFILE", "off")
    assert fastdds_runtime_args(pkg_dir, Package(name="demo", ros_distro="kilted")) == ([], [])

    # Missing file warns and skips gracefully
    monkeypatch.setenv("AIRFIELD_FASTDDS_PROFILE", str(tmp_path / "missing.xml"))
    assert fastdds_runtime_args(pkg_dir, Package(name="demo", ros_distro="kilted")) == ([], [])


def test_scrub_stale_fastdds_shm_ports(tmp_path, monkeypatch):
    import os
    import time
    from airfield.cli.package_exec import scrub_stale_fastdds_shm_ports

    monkeypatch.delenv("AIRFIELD_SCRUB_FASTDDS_SHM", raising=False)
    shm = tmp_path / "shm"
    shm.mkdir()
    old_t = time.time() - 60.0

    # 1. Old 0-byte port + mutex -> MUST be removed
    zombie = shm / "fastdds_port7007"
    zombie.write_bytes(b"")
    os.utime(zombie, (old_t, old_t))
    zombie_mtx = shm / "sem.fastdds_port7007_mutex"
    zombie_mtx.write_bytes(b"x" * 32)

    # 2. Healthy non-empty port -> MUST stay
    healthy = shm / "fastdds_port7000"
    healthy.write_bytes(b"x" * 52416)
    os.utime(healthy, (old_t, old_t))
    healthy_mtx = shm / "sem.fastdds_port7000_mutex"
    healthy_mtx.write_bytes(b"x" * 32)

    # 3. 0-byte _el lock file -> NEVER remove
    el_lock = shm / "fastdds_port7000_el"
    el_lock.write_bytes(b"")
    os.utime(el_lock, (old_t, old_t))

    # 4. Fresh (<10s) 0-byte port -> MUST stay (might be mid-init)
    fresh = shm / "fastdds_port7009"
    fresh.write_bytes(b"")

    removed = scrub_stale_fastdds_shm_ports(shm_dir=shm, min_age_sec=10.0)
    assert removed == 1
    assert not zombie.exists()
    assert not zombie_mtx.exists()
    assert healthy.exists() and healthy_mtx.exists()
    assert el_lock.exists()
    assert fresh.exists()

    # Opt-out via env var
    zombie2 = shm / "fastdds_port7008"
    zombie2.write_bytes(b"")
    os.utime(zombie2, (old_t, old_t))
    monkeypatch.setenv("AIRFIELD_SCRUB_FASTDDS_SHM", "0")
    assert scrub_stale_fastdds_shm_ports(shm_dir=shm, min_age_sec=10.0) == 0
    assert zombie2.exists()
