import os
from pathlib import Path
import subprocess
import time
from typing import Iterable, List, Optional, Sequence, Set, Tuple

import typer

from airfield.config import complete_plan_name, is_arm_mac, plan_names, require_project_root
from airfield.runtime import is_apptainer_engine


def _tmux_sessions(tmux_cmd: Sequence[str] = ("tmux",)) -> List[str]:
    # Plans run as tmux sessions, so a host without tmux has none to tear down.
    # Report that instead of dying on FileNotFoundError, so --prune can still
    # sweep containers left over from a run started elsewhere.
    try:
        result = subprocess.run(
            [*tmux_cmd, "list-sessions", "-F", "#{session_name}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        print("tmux not found; no plan sessions to tear down.")
        return []

    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _session_pane_pids(name: str, tmux_cmd: Sequence[str] = ("tmux",)) -> Set[int]:
    try:
        result = subprocess.run(
            [*tmux_cmd, "list-panes", "-s", "-t", f"={name}", "-F", "#{pane_pid}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return set()
    if result.returncode != 0:
        return set()
    pids: Set[int] = set()
    for line in result.stdout.splitlines():
        s = line.strip()
        if s.isdigit():
            pids.add(int(s))
    return pids


def _descendant_pids(roots: Iterable[int]) -> Set[int]:
    seed = {p for p in roots if p > 0}
    if not seed:
        return set()
    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid=,ppid="],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return seed
    if proc.returncode != 0:
        return seed

    children: dict[int, List[int]] = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        children.setdefault(ppid, []).append(pid)

    exclude = {os.getpid(), os.getppid()}
    seen: Set[int] = set(seed) - exclude
    queue: List[int] = list(seen)
    while queue:
        cur = queue.pop()
        for ch in children.get(cur, ()):
            if ch not in seen and ch not in exclude:
                seen.add(ch)
                queue.append(ch)
    return seen


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    stat_path = Path(f"/proc/{pid}/stat")
    try:
        stat = stat_path.read_text(encoding="utf-8", errors="replace")
        rparen = stat.rfind(")")
        if rparen != -1:
            state = stat[rparen + 2 : rparen + 3]
            if state == "Z":
                return False
    except OSError:
        return False
    return True


def _running_airfield_containers() -> Set[str]:
    if not is_arm_mac() and is_apptainer_engine():
        return set()
    try:
        result = subprocess.run(
            ["docker", "ps", "--filter", "name=airfield-run-", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, PermissionError):
        return set()
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def _containers_for_pids(pids: Set[int], running: Set[str]) -> Set[str]:
    if not pids or not running:
        return set()
    prefixes = tuple(f"airfield-run-{pid}-" for pid in pids)
    return {name for name in running if name.startswith(prefixes)}


def _tmux_socket_path() -> Path:
    base = Path(os.environ.get("TMUX_TMPDIR") or "/tmp")
    return base / f"tmux-{os.getuid()}" / "default"


def _tmux_server_exiting(tmux_cmd: Sequence[str] = ("tmux",)) -> bool:
    """Return True if the default tmux server has no live sessions yet is still shutting down."""
    if _tmux_sessions(tmux_cmd):
        return False
    if not _tmux_socket_path().exists():
        return False
    try:
        probe = subprocess.run(
            [*tmux_cmd, "list-sessions"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return False
    if probe.returncode == 0:
        return False
    err = (probe.stderr or "").lower()
    if "server exited unexpectedly" in err or "lost server" in err:
        return True
    # Only wait on a lingering socket if it was not already cleanly refused/removed.
    if "no server running" in err or "no such file or directory" in err:
        return False
    return _tmux_socket_path().exists()


def _kill_session(name: str, tmux_cmd: Sequence[str] = ("tmux",)) -> bool:
    return subprocess.run([*tmux_cmd, "kill-session", "-t", f"={name}"], check=False).returncode == 0


def _wait_for_teardown(
    targets: Sequence[str],
    tracked_pids: Set[int],
    tracked_containers: Set[str],
    *,
    timeout: float = 20.0,
    poll: float = 0.15,
    tmux_cmd: Sequence[str] = ("tmux",),
) -> Tuple[bool, List[str]]:
    """Wait until killed sessions, dying tmux server, pane trees, and containers finish stopping."""
    target_set = set(targets)
    all_pids = set(tracked_pids)
    all_containers = set(tracked_containers)
    deadline = time.monotonic() + max(0.0, float(timeout))

    while True:
        all_pids |= _descendant_pids(all_pids)
        live_pids = {p for p in all_pids if _pid_alive(p)}

        running_ctrs = _running_airfield_containers() if (all_containers or live_pids) else set()
        if live_pids and running_ctrs:
            all_containers |= _containers_for_pids(all_pids, running_ctrs)
        live_containers = all_containers & running_ctrs

        live_sessions = target_set & set(_tmux_sessions(tmux_cmd))
        server_exiting = _tmux_server_exiting(tmux_cmd)

        remaining: List[str] = []
        if live_sessions:
            remaining.append(f"tmux session(s): {', '.join(sorted(live_sessions))}")
        if server_exiting:
            remaining.append("tmux server still exiting")
        if live_pids:
            remaining.append(f"{len(live_pids)} process(es)")
        if live_containers:
            remaining.append(f"{len(live_containers)} container(s)")

        if not remaining:
            return True, []
        if time.monotonic() >= deadline:
            return False, remaining
        time.sleep(poll)


def _prune_containers() -> None:
    # airfield-run-* containers are explicitly named only for Docker runs
    # (see run_container_foreground). If Docker isn't installed, skip.
    if not is_arm_mac() and is_apptainer_engine():
        print("Apptainer runs foreground containers without daemon state; skipping airfield-run-* container prune.")
        return
    try:
        result = subprocess.run(
            ["docker", "ps", "-aq", "--filter", "name=airfield-run-"],
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, PermissionError):
        print("Docker not found; skipping airfield-run-* container prune.")
        return

    ids = [i for i in (result.stdout or "").split() if i]
    if not ids:
        print("No airfield-run-* containers to prune.")
        return
    subprocess.run(["docker", "rm", "-f", *ids], stdout=subprocess.DEVNULL, check=False)
    print(f"Pruned {len(ids)} airfield container(s).")


def run(
    plan_name: Optional[str] = typer.Argument(
        None,
        help="Plan/session to tear down (default: every running session that matches a plan)",
        autocompletion=complete_plan_name,
    ),
    prune: bool = typer.Option(
        False,
        "--prune",
        help="Also force-remove ALL Docker airfield-run-* containers (crash cleanup; affects every airfield session on this host)",
    ),
    timeout: float = typer.Option(
        20.0,
        "--timeout",
        help="Seconds to wait for tmux server, session processes, and containers to finish stopping (0 to skip waiting)",
    ),
):
    """Tear down a plan's tmux session and wait for it to finish stopping.

    Killing the session SIGHUPs each pane's airfield process, which stops its
    own container (see run_container_foreground), so a plain `down` waits until
    the session, its processes, any exiting tmux server, and its containers have
    stopped before returning. Use --prune to force-remove leftover containers
    after hard crashes (SIGKILL, power loss).
    """
    root = require_project_root()
    sessions = _tmux_sessions()

    if plan_name:
        targets = [plan_name] if plan_name in sessions else []
        if not targets:
            print(f"No running tmux session named '{plan_name}'.")
    else:
        plans = set(plan_names(root))
        targets = [s for s in sessions if s in plans]
        if not targets:
            print("No running plan sessions found.")

    tracked_pids: Set[int] = set()
    for name in targets:
        tracked_pids |= _descendant_pids(_session_pane_pids(name))
    tracked_containers = _containers_for_pids(tracked_pids, _running_airfield_containers()) if tracked_pids else set()

    killed: List[str] = []
    for name in targets:
        if _kill_session(name):
            print(f"Killed tmux session '{name}' (its containers stop via SIGHUP teardown).")
            killed.append(name)
        else:
            print(f"Failed to kill tmux session '{name}'.")

    if killed and timeout > 0:
        ok, remaining = _wait_for_teardown(killed, tracked_pids, tracked_containers, timeout=timeout)
        if ok:
            suffix = f" and {len(tracked_containers)} container(s)" if tracked_containers else ""
            print(f"Teardown complete (stopped {len(killed)} session(s){suffix}).")
        else:
            print(
                f"Warning: timed out after {timeout:.0f}s waiting for teardown ({'; '.join(remaining)}). "
                "Re-run with --prune if orphaned containers remain."
            )

    if prune:
        _prune_containers()
