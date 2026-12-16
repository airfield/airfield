import subprocess
import yaml

from airfield.main import app


def _write_project(root, scripts=None):
    data = {
        "kind": "project",
        "name": "demo_ws",
        "version": "0.1.0",
        "ros_distro": "jazzy",
    }
    if scripts is not None:
        data["scripts"] = scripts
    (root / "airfield.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_host_run_lists_scripts_when_no_name_given(cli_runner, temp_workspace):
    _write_project(
        temp_workspace,
        scripts={
            "pair-joystick": {
                "cmd": "scripts/bluetooth_controller_manager.sh pair",
                "description": "Pair PS4 controller",
            },
            "status-check": "scripts/check.sh",
        },
    )

    result = cli_runner.invoke(app, ["run"])

    assert result.exit_code == 0, result.output
    assert "pair-joystick" in result.output
    assert "Pair PS4 controller" in result.output
    assert "status-check" in result.output
    assert "scripts/check.sh" in result.output


def test_host_run_warns_when_no_scripts_defined(cli_runner, temp_workspace):
    _write_project(temp_workspace)

    result = cli_runner.invoke(app, ["run"])

    assert result.exit_code == 0, result.output
    assert "No host scripts defined" in result.output


def test_host_run_executes_string_script_and_forwards_args(cli_runner, temp_workspace, mocker):
    _write_project(temp_workspace, scripts={"hello": "echo hi"})
    mock_run = mocker.patch("airfield.cli.host_run.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0)

    result = cli_runner.invoke(app, ["run", "hello", "--", "--flag", "two words"])

    assert result.exit_code == 0, result.output
    mock_run.assert_called_once_with(
        ["/bin/bash", "-lc", "echo hi --flag 'two words'"],
        cwd=str(temp_workspace.resolve()),
    )


def test_host_run_executes_dict_script_in_configured_workdir(cli_runner, temp_workspace, mocker):
    subdir = temp_workspace / "scripts"
    subdir.mkdir()
    _write_project(
        temp_workspace,
        scripts={
            "pair-joystick": {
                "cmd": "./bluetooth_controller_manager.sh pair",
                "description": "Pair a PS4 controller",
                "workdir": "scripts",
            }
        },
    )
    mock_run = mocker.patch("airfield.cli.host_run.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0)

    result = cli_runner.invoke(app, ["run", "pair-joystick"])

    assert result.exit_code == 0, result.output
    mock_run.assert_called_once_with(
        ["/bin/bash", "-lc", "./bluetooth_controller_manager.sh pair"],
        cwd=str(subdir.resolve()),
    )


def test_host_run_propagates_exit_code(cli_runner, temp_workspace, mocker):
    _write_project(temp_workspace, scripts={"fail": "exit 7"})
    mock_run = mocker.patch("airfield.cli.host_run.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=7)

    result = cli_runner.invoke(app, ["run", "fail"])

    assert result.exit_code == 7


def test_host_run_exits_130_on_keyboard_interrupt(cli_runner, temp_workspace, mocker):
    _write_project(temp_workspace, scripts={"wait": "sleep 10"})
    mocker.patch("airfield.cli.host_run.subprocess.run", side_effect=KeyboardInterrupt)

    result = cli_runner.invoke(app, ["run", "wait"])

    assert result.exit_code == 130


def test_host_run_rejects_unknown_script(cli_runner, temp_workspace):
    _write_project(temp_workspace, scripts={"pair-joystick": "scripts/pair.sh"})

    result = cli_runner.invoke(app, ["run", "missing"])

    assert result.exit_code != 0
    assert "Unknown host script 'missing'" in result.output
    assert "pair-joystick" in result.output


def test_host_run_refuses_inside_container(cli_runner, temp_workspace, monkeypatch):
    _write_project(temp_workspace, scripts={"pair-joystick": "scripts/pair.sh"})
    monkeypatch.setenv("IN_AIRFIELD_CONTAINER", "1")

    result = cli_runner.invoke(app, ["run", "pair-joystick"])

    assert result.exit_code == 1
    assert "outside an Airfield container" in result.output
