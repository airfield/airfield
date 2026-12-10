import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from airfield.cli import down
from airfield.main import app


def test_containers_for_pids_matches_prefix_only():
    running = {
        "airfield-run-1234-abcd1234",
        "airfield-run-5678-ef901234",
        "airfield-run-12340-zzzz9999",
        "unrelated-container",
    }
    assert down._containers_for_pids({1234, 9999}, running) == {"airfield-run-1234-abcd1234"}


def test_pid_alive_checks_self_and_missing():
    assert down._pid_alive(os.getpid())
    assert not down._pid_alive(99999999)


def test_wait_for_teardown_times_out_when_container_remains():
    # One `with` per line keeps this readable on Python 3.8, which has no
    # parenthesized context managers.
    with patch.object(down, "_descendant_pids", return_value=set()), \
            patch.object(down, "_pid_alive", return_value=False), \
            patch.object(down, "_running_airfield_containers", return_value={"airfield-run-123-abc"}), \
            patch.object(down, "_tmux_sessions", return_value=[]), \
            patch.object(down, "_tmux_server_exiting", return_value=False):
        ok, remaining = down._wait_for_teardown(
            ["demo"],
            set(),
            {"airfield-run-123-abc"},
            timeout=0.15,
            poll=0.03,
        )
    assert not ok
    assert "1 container(s)" in remaining


def test_project_down_waits_for_teardown_and_reports(cli_runner, temp_workspace):
    cli_runner.invoke(app, ["project", "init", "."])
    (temp_workspace / "plans").mkdir(exist_ok=True)
    (temp_workspace / "plans" / "demo.yaml").write_text("name: demo\n", encoding="utf-8")

    with patch.object(down, "_tmux_sessions", return_value=["demo"]), \
            patch.object(down, "_session_pane_pids", return_value={1234}), \
            patch.object(down, "_descendant_pids", return_value={1234}), \
            patch.object(down, "_running_airfield_containers", return_value={"airfield-run-1234-abc"}), \
            patch.object(down, "_kill_session", return_value=True) as m, \
            patch.object(down, "_wait_for_teardown", return_value=(True, [])) as w:
        result = cli_runner.invoke(app, ["project", "down", "demo"])
    assert result.exit_code == 0
    m.assert_called_once_with("demo")
    w.assert_called_once_with(["demo"], {1234}, {"airfield-run-1234-abc"}, timeout=20.0)
    assert "Teardown complete" in result.output


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_down_then_immediate_up_has_no_tmux_server_race(tmp_path, monkeypatch):
    child_script = tmp_path / "slow_sighup.py"
    child_script.write_text(
        "import signal, time\n"
        "stop = False\n"
        "def h(_s, _f):\n"
        "    global stop\n"
        "    stop = True\n"
        "signal.signal(signal.SIGHUP, h)\n"
        "signal.signal(signal.SIGTERM, h)\n"
        "while not stop:\n"
        "    time.sleep(0.05)\n"
        "time.sleep(0.45)\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))

    try:
        for _ in range(2):
            r_new = subprocess.run(
                ["tmux", "new-session", "-d", "-s", "demo", sys.executable, str(child_script)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_new.returncode == 0, r_new.stderr
            time.sleep(0.2)

            pids = down._descendant_pids(down._session_pane_pids("demo"))
            assert pids
            t0 = time.monotonic()
            assert down._kill_session("demo")
            ok, remaining = down._wait_for_teardown(["demo"], pids, set(), timeout=5.0, poll=0.05)
            elapsed = time.monotonic() - t0

            assert ok, remaining
            assert elapsed >= 0.35
            assert not down._tmux_server_exiting()

            r_up = subprocess.run(
                ["tmux", "new-session", "-d", "-s", "demo", "sleep", "5"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_up.returncode == 0, r_up.stderr
            assert "server exited unexpectedly" not in r_up.stderr

            assert down._kill_session("demo")
            ok2, rem2 = down._wait_for_teardown(["demo"], set(), set(), timeout=5.0, poll=0.05)
            assert ok2, rem2
    finally:
        subprocess.run(["tmux", "kill-server"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
