from __future__ import annotations

import os
import pwd
import subprocess
from pathlib import Path

import pytest
import typer

from airfield.builder import BUILD_HOME, BUILD_UID, INIT_SCRIPT, SKEL_DIR, Builder
from airfield.cli import docker_cleanup, doctor, down, status, tools_system
from airfield.cli.package_exec import (
    build_apptainer_exec_cmd,
    build_package_image,
    container_home,
    gpu_runtime_args,
)
from airfield.main import app
from airfield.models import Dependency, Package
from airfield.runtime import (
    apptainer_binary,
    apptainer_build_restriction_hint,
    apptainer_images_dir,
    apptainer_latest_path,
    apptainer_sif_path,
    detect_apptainer_build_restriction,
    detect_container_engine,
    is_apptainer_engine,
)


def _which_only(*available: str):
    available_set = set(available)

    def _which(name: str):
        if name in available_set:
            return f"/usr/bin/{name}"
        return None

    return _which


def test_detect_container_engine_precedence(monkeypatch, mocker):
    monkeypatch.delenv("AIRFIELD_CONTAINER_ENGINE", raising=False)
    mocker.patch("airfield.runtime.is_arm_mac", return_value=False)

    mocker.patch("airfield.runtime.shutil.which", side_effect=_which_only("docker", "apptainer"))
    assert detect_container_engine() == "docker"
    assert not is_apptainer_engine()

    mocker.patch("airfield.runtime.shutil.which", side_effect=_which_only("apptainer", "singularity"))
    assert detect_container_engine() == "apptainer"
    assert is_apptainer_engine()
    assert apptainer_binary() == "apptainer"

    mocker.patch("airfield.runtime.shutil.which", side_effect=_which_only("singularity"))
    assert detect_container_engine() == "singularity"
    assert is_apptainer_engine()
    assert apptainer_binary() == "singularity"

    mocker.patch("airfield.runtime.shutil.which", side_effect=_which_only())
    assert detect_container_engine() == "docker"

    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    assert detect_container_engine() == "apptainer"


def test_generate_apptainer_def_ros_and_non_ros(monkeypatch):
    monkeypatch.setenv("AIRFIELD_TORCH_INSTALL_TARGET", "gpu")
    monkeypatch.setenv("AIRFIELD_TORCH_GPU_WHL_TAG", "cu124")
    pkg = Package(name="nav", ros_distro="jazzy")
    deps = [
        Dependency(
            name="custom",
            apt=["libfoo-dev"],
            pip=["numpy>=1.26"],
            system=["echo sys-step"],
            user=["echo user-step"],
        )
    ]
    builder = Builder(package=pkg, dependencies=deps, target_device="x86_64")
    definition = builder.generate_apptainer_def(labels={"airfield.tag": "deadbeef1234"})

    assert "Bootstrap: docker" in definition
    assert "From: osrf/ros:jazzy-desktop" in definition
    assert "%files" in definition
    assert "airfield-init.sh /opt/airfield-init.sh" in definition
    assert "airfield-entry.sh /opt/airfield-entry.sh" in definition
    assert "airfield-pip-check.sh /opt/airfield-pip-check.sh" in definition
    assert "export ROS_DISTRO=jazzy" in definition
    assert "export TORCH_GPU_WHL_TAG=cu124" in definition
    assert "apt-get install -y libfoo-dev" in definition
    assert "echo sys-step" in definition
    assert "echo user-step" in definition
    assert f"setpriv --reuid {BUILD_UID} --regid {BUILD_UID}" in definition
    assert SKEL_DIR in definition
    assert BUILD_HOME in definition
    assert "export IN_AIRFIELD_CONTAINER=1" in definition
    assert "airfield.tag deadbeef1234" in definition

    tool_builder = Builder(package=Package(name="tool", base_image="/tmp/base.sif"), dependencies=[], target_device="arm64")
    tool_def = tool_builder.generate_apptainer_def()
    assert "Bootstrap: localimage" in tool_def
    assert "From: /tmp/base.sif" in tool_def
    assert "airfield-entry.sh" not in tool_def


def test_builder_build_apptainer_success_and_restriction_hint(tmp_path, monkeypatch, mocker, capsys):
    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    monkeypatch.setenv("AIRFIELD_APPTAINER_IMAGE_DIR", str(tmp_path / "images"))
    mocker.patch("airfield.builder.is_arm_mac", return_value=False)
    mocker.patch("airfield.builder.apptainer_binary", return_value="apptainer")

    def _fake_progress(cmd, cwd, image_name, env=None):
        tmp_out = Path(cmd[-2])
        tmp_out.parent.mkdir(parents=True, exist_ok=True)
        tmp_out.write_bytes(b"fake-sif")
        return subprocess.CompletedProcess(cmd, 0, stdout="OK", stderr="")

    mocker.patch("airfield.builder.run_build_with_progress", side_effect=_fake_progress)
    builder = Builder(package=Package(name="sim"), dependencies=[], target_device="x86_64")
    ok, image_path = builder.build(context_dir=tmp_path, tag="abcdef012345", labels={"airfield.tag": "abcdef012345"})

    assert ok is True
    assert Path(image_path).is_file()
    assert image_path.endswith("airfield-pkg-sim_abcdef012345.sif")
    latest = apptainer_latest_path("sim")
    assert latest.is_symlink()
    assert os.readlink(latest) == "airfield-pkg-sim_abcdef012345.sif"

    # Simulate UTCS / Ubuntu 24.04 AppArmor setgroups failure
    def _fail_progress(cmd, cwd, image_name, env=None):
        return subprocess.CompletedProcess(
            cmd,
            255,
            stdout="",
            stderr="ERROR  : Could not write info to setgroups: Permission denied",
        )

    mocker.patch("airfield.builder.run_build_with_progress", side_effect=_fail_progress)
    ok_fail, _ = builder.build(context_dir=tmp_path, tag="111122223333")
    assert ok_fail is False
    out = capsys.readouterr().out
    assert "image_registry" in out
    assert "/etc/subuid" in out


def test_build_package_image_apptainer_reuse_pull_and_cleanup(tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    monkeypatch.setenv("AIRFIELD_APPTAINER_IMAGE_DIR", str(tmp_path / "images"))
    mocker.patch("airfield.cli.package_exec.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.package_exec.apptainer_binary", return_value="apptainer")

    proj = tmp_path / "proj"
    pkg_dir = proj / "packages" / "sim"
    (pkg_dir / "src").mkdir(parents=True)
    (proj / "airfield.yaml").write_text(
        "kind: project\nname: proj\nimage_registry: ghcr.io/ut-av/roboracer\n",
        encoding="utf-8",
    )
    (pkg_dir / "airfield.yaml").write_text("kind: package\nname: sim\n", encoding="utf-8")

    pkg = Package.load(pkg_dir / "airfield.yaml")
    tag = Builder(package=pkg, dependencies=[], target_device="x86_64").fingerprint()

    stale = apptainer_sif_path("sim", "000000000000")
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"old")

    # 1. Registry pull path creates fingerprinted SIF and drops stale SIF
    def _fake_pull(cmd, **kwargs):
        if cmd[:2] == ["apptainer", "pull"]:
            assert cmd[:3] == ["apptainer", "pull", "--force"]
            assert cmd[4] == f"docker://ghcr.io/ut-av/roboracer:sim-{tag}"
            Path(cmd[3]).write_bytes(b"pulled-sif")
            return subprocess.CompletedProcess(cmd, 0)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    pull_mock = mocker.patch("airfield.cli.package_exec.subprocess.run", side_effect=_fake_pull)
    img = build_package_image(pkg_dir, pkg, [], target_device="x86_64")
    assert img == str(apptainer_sif_path("sim", tag))
    assert Path(img).is_file()
    assert not stale.exists()
    pull_calls = [c for c in pull_mock.call_args_list if c.args[0][:2] == ["apptainer", "pull"]]
    assert len(pull_calls) == 1

    # 2. Second invocation reuses local SIF without pulling or building
    pull_mock.reset_mock()
    img2 = build_package_image(pkg_dir, pkg, [], target_device="x86_64")
    assert img2 == img
    pull_calls_2 = [c for c in pull_mock.call_args_list if c.args[0][:2] == ["apptainer", "pull"]]
    assert len(pull_calls_2) == 0

    # 3. --push is rejected on Apptainer
    with pytest.raises(typer.Exit):
        build_package_image(pkg_dir, pkg, [], target_device="x86_64", push=True)


def test_build_apptainer_exec_cmd_and_gpu_args(tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    monkeypatch.setenv("AIRFIELD_TORCH_INSTALL_TARGET", "gpu")
    mocker.patch("airfield.cli.package_exec.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.package_exec.shutil.which", return_value=None)
    mocker.patch("airfield.cli.package_exec.container_home", return_value="/u/tsoi")

    assert gpu_runtime_args() == ["--nv"]

    # When AIRFIELD_CONTAINER_ENGINE=apptainer overrides a host that also has
    # /usr/bin/docker (e.g. podman-docker on UTCS Ubuntu 24.04 workstations),
    # gpu_runtime_args() must still return Apptainer "--nv" rather than Docker "-e" flags.
    mocker.patch("airfield.cli.package_exec.shutil.which", return_value="/usr/bin/docker")
    assert gpu_runtime_args() == ["--nv"]

    cmd = build_apptainer_exec_cmd(
        image_name="/tmp/sim.sif",
        mount_args=[
            "-v", "/host/src:/u/tsoi/workspace/src/sim",
            "-v", "/tmp/.X11-unix:/tmp/.X11-unix",
            "-v", "/dev/input:/dev/input",
            "--device-cgroup-rule", "c 13:* rmw",
            "--device", "/dev/ttyACM0",
            "--group-add", "dialout",
        ],
        env_args=[
            "-e", "AIRFIELD_UID=1000",
            "-e", "HOME=/should-be-ignored",
            "-e", "AIRFIELD_HOME=/u/tsoi",
        ],
        workdir="/u/tsoi/workspace/src/sim",
        gpu_args=["--nv"],
        container_cmd=["/opt/airfield-init.sh", "/bin/bash", "-lc", "echo hi"],
        ephemeral_home=tmp_path / "ephemeral",
        binary="apptainer",
    )

    assert cmd[:6] == [
        "apptainer", "exec", "--cleanenv", "--writable-tmpfs", "-H", f"{tmp_path / 'ephemeral'}:/u/tsoi"
    ]
    assert "-B" in cmd
    assert "/host/src:/u/tsoi/workspace/src/sim" in cmd
    assert "/tmp/.X11-unix:/tmp/.X11-unix" in cmd
    assert "/dev/input:/dev/input" not in cmd
    assert "--device-cgroup-rule" not in cmd
    assert "/dev/ttyACM0" not in cmd
    assert "--group-add" not in cmd
    assert "HOME=/should-be-ignored" not in cmd
    assert "--env" in cmd and "AIRFIELD_UID=1000" in cmd
    assert "--nv" in cmd
    assert cmd[-5:] == ["/tmp/sim.sif", "/opt/airfield-init.sh", "/bin/bash", "-lc", "echo hi"]


def test_init_script_populates_writable_home_when_unprivileged(tmp_path, monkeypatch):
    if os.getuid() == 0:
        pytest.skip("needs an unprivileged user")

    skel = tmp_path / "skel"
    bhome = tmp_path / "bhome"
    target_home = tmp_path / "ephemeral_home"
    skel.mkdir()
    bhome.mkdir()
    target_home.mkdir()
    (skel / ".bashrc").write_text("source /opt/ros/jazzy/setup.bash\n", encoding="utf-8")
    (bhome / ".local").mkdir()
    (bhome / ".local" / "marker").write_text("pip-pkg\n", encoding="utf-8")

    script_text = (
        INIT_SCRIPT
        .replace("/opt/airfield-skel", str(skel))
        .replace("/opt/airfield-home", str(bhome))
    )
    script = tmp_path / "init.sh"
    script.write_text(script_text, encoding="utf-8")

    monkeypatch.setenv("AIRFIELD_UID", str(os.getuid()))
    monkeypatch.setenv("AIRFIELD_GID", str(os.getgid()))
    monkeypatch.setenv("AIRFIELD_USER", "alice")
    monkeypatch.setenv("AIRFIELD_HOME", str(target_home))

    res = subprocess.run(
        ["bash", str(script), "sh", "-c", 'echo "$HOME:$USER:$(cat $HOME/.bashrc | tr -d "\\n"):$(cat $HOME/.local/marker)"'],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == f"{target_home}:alice:source /opt/ros/jazzy/setup.bash:pip-pkg"
    assert (target_home / "workspace" / "src").is_dir()


def test_container_home_respects_linux_pw_dir(monkeypatch):
    monkeypatch.setattr(
        pwd,
        "getpwuid",
        lambda uid: pwd.struct_passwd(("tsoi", "x", 46911, 2046911, "", "/u/tsoi", "/bin/zsh")),
    )
    monkeypatch.setattr(os, "getuid", lambda: 46911)

    monkeypatch.setattr("airfield.cli.package_exec.platform.system", lambda: "Linux")
    assert container_home() == "/u/tsoi"

    monkeypatch.setattr("airfield.cli.package_exec.platform.system", lambda: "Darwin")
    assert container_home() == "/home/tsoi"


def test_cli_lifecycle_commands_support_apptainer(tmp_path, cli_runner, monkeypatch, mocker):
    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    img_dir = tmp_path / "images"
    monkeypatch.setenv("AIRFIELD_APPTAINER_IMAGE_DIR", str(img_dir))

    # doctor
    mocker.patch("airfield.cli.doctor.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.doctor.apptainer_binary", return_value="apptainer")
    mocker.patch("airfield.cli.doctor.shutil.which", side_effect=lambda x: f"/usr/bin/{x}" if x in {"apptainer", "git", "tmux", "tmuxinator"} else None)
    mocker.patch("airfield.cli.doctor.detect_apptainer_build_restriction", return_value=None)
    mocker.patch("airfield.cli.doctor._check_airfield_update", return_value=("pass", "Airfield update", "up-to-date"))
    mocker.patch("airfield.cli.doctor._check_git_hook", return_value=None)
    mocker.patch("airfield.cli.doctor._check_shell_completion", return_value=("pass", "Shell completion", "ok"))
    mocker.patch("airfield.cli.doctor._check_gpu_accelerator", return_value=("warn", "GPU accelerator", "none"))
    mocker.patch(
        "airfield.cli.doctor.subprocess.run",
        return_value=subprocess.CompletedProcess(["/usr/bin/apptainer", "--version"], 0, stdout="apptainer version 1.4.5\n", stderr=""),
    )
    res_doc = cli_runner.invoke(app, ["doctor"])
    assert res_doc.exit_code == 0, res_doc.output
    assert "apptainer version 1.4.5" in res_doc.output

    # status + cleanup
    pkg_dir = tmp_path / "pkg"
    (pkg_dir / "src").mkdir(parents=True)
    (pkg_dir / "airfield.yaml").write_text("kind: package\nname: sim\n", encoding="utf-8")
    sif = apptainer_images_dir() / "airfield-pkg-sim_abcdef012345.sif"
    sif.write_bytes(b"sif")
    latest = apptainer_latest_path("sim")
    latest.symlink_to(sif.name)

    mocker.patch("airfield.cli.status.is_arm_mac", return_value=False)
    summary = status._docker_summary("airfield-pkg-sim:latest")
    assert summary == {"docker_available": True, "image_exists": True, "container_count": 0}

    docker_cleanup.cleanup_package_container_artifacts(pkg_dir)
    assert not sif.exists()
    assert not latest.exists()
    assert docker_cleanup.cleanup_all_airfield_containers() == 0

    # down
    assert down._running_airfield_containers() == set()

    # tools system setup & clean --cache
    mocker.patch("airfield.cli.tools_system.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.tools_system.shutil.which", return_value="/usr/bin/apptainer")
    run_mock = mocker.patch(
        "airfield.cli.tools_system.subprocess.run",
        return_value=subprocess.CompletedProcess(["apptainer"], 0, stdout="apptainer version 1.4.5\n", stderr=""),
    )
    res_setup = cli_runner.invoke(app, ["system", "setup"])
    assert res_setup.exit_code == 0, res_setup.output
    res_clean = cli_runner.invoke(app, ["system", "clean", "--cache"])
    assert res_clean.exit_code == 0, res_clean.output
    assert any(call.args[0] == ["apptainer", "cache", "clean", "--force"] for call in run_mock.call_args_list)

    # package cmd routes through apptainer exec
    mocker.patch("airfield.cli.pkg_cmd.is_arm_mac", return_value=False)
    mocker.patch("airfield.cli.pkg_cmd.resolve_package_context", return_value=(pkg_dir, Package(name="sim"), [], pkg_dir / "src"))
    mocker.patch("airfield.cli.pkg_cmd.build_package_image", return_value=str(sif))
    mocker.patch("airfield.cli.pkg_cmd.docker_mount_args", return_value=[])
    mocker.patch("airfield.cli.pkg_cmd.gpu_runtime_args", return_value=["--nv"])
    fg_mock = mocker.patch("airfield.cli.pkg_cmd.run_container_foreground", return_value=0)
    res_cmd = cli_runner.invoke(app, ["package", "cmd", str(pkg_dir), "--", "echo", "hello"])
    assert res_cmd.exit_code == 0, res_cmd.output
    exec_cmd = fg_mock.call_args[0][0]
    assert exec_cmd[:3] == ["apptainer", "exec", "--cleanenv"]
    assert "--nv" in exec_cmd
    assert str(sif) in exec_cmd

    # hint check
    assert apptainer_build_restriction_hint("ERROR : Could not write info to setgroups: Permission denied") is not None
    assert apptainer_build_restriction_hint("some unrelated error") is None


def test_detect_apptainer_build_restriction_apparmor_brace_expansion(tmp_path, monkeypatch):
    from airfield import runtime

    restrict = tmp_path / "restrict"
    subuid = tmp_path / "subuid"
    profile = tmp_path / "apptainer"
    local_profile = tmp_path / "local_apptainer"

    restrict.write_text("1\n", encoding="utf-8")
    subuid.write_text("otheruser:100000:65536\n", encoding="utf-8")
    profile.write_text(
        "profile apptainer /usr/{bin/apptainer,libexec/apptainer/bin/starter{,-suid}} flags=(unconfined) {\n"
        "  userns,\n"
        "}\n",
        encoding="utf-8",
    )

    real_path = Path

    def _fake_path(arg):
        mapping = {
            "/proc/sys/kernel/apparmor_restrict_unprivileged_userns": restrict,
            "/etc/subuid": subuid,
            "/etc/apparmor.d/apptainer": profile,
            "/etc/apparmor.d/local/apptainer": local_profile,
        }
        return mapping.get(arg, real_path(arg))

    monkeypatch.setattr(runtime, "Path", _fake_path)
    monkeypatch.setattr(
        runtime.pwd,
        "getpwuid",
        lambda uid: pwd.struct_passwd(("tsoi", "x", 46911, 2046911, "", "/u/tsoi", "/bin/zsh")),
    )
    assert detect_apptainer_build_restriction() is None

    profile.write_text(
        "profile apptainer /usr/libexec/apptainer/bin/starter{,-suid} flags=(unconfined) {\n"
        "}\n",
        encoding="utf-8",
    )
    msg = detect_apptainer_build_restriction()
    assert msg is not None and "tsoi" in msg


def test_container_engine_alias_detects_podman_shell_wrapper(tmp_path, monkeypatch, mocker):
    from airfield.cli.package_exec import _container_engine_alias

    wrapper = tmp_path / "docker"
    wrapper.write_text('#!/bin/sh\nexec /usr/bin/podman "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)

    monkeypatch.delenv("AIRFIELD_CONTAINER_ENGINE", raising=False)
    mocker.patch("airfield.runtime.is_arm_mac", return_value=False)
    mocker.patch("airfield.runtime.shutil.which", return_value=str(wrapper))
    mocker.patch("airfield.cli.package_exec.shutil.which", return_value=str(wrapper))
    assert _container_engine_alias() == "podman"

    monkeypatch.setenv("AIRFIELD_CONTAINER_ENGINE", "apptainer")
    assert _container_engine_alias() == "apptainer"
