#!/usr/bin/env bash
# Stop this checkout's local Branespace services, then verify development ports.
# Usage: bash tools/development/stop-dev-services.sh [--dry-run] [--timeout 10]
# Python is used only for portable process-tree bookkeeping; no packages needed.
set -euo pipefail

BRANESPACE_STOP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
if [[ -x "$BRANESPACE_STOP_ROOT/.venv/bin/python" ]]; then
  BRANESPACE_STOP_PYTHON="$BRANESPACE_STOP_ROOT/.venv/bin/python"
else
  BRANESPACE_STOP_PYTHON="$(command -v python3 || true)"
fi
if [[ -z "$BRANESPACE_STOP_PYTHON" ]]; then
  echo "Python 3 is required (the Core .venv is supported)." >&2
  exit 1
fi
for BRANESPACE_STOP_COMMAND in ps lsof; do
  if ! command -v "$BRANESPACE_STOP_COMMAND" >/dev/null 2>&1; then
    echo "Missing required command: $BRANESPACE_STOP_COMMAND" >&2
    exit 1
  fi
done

exec "$BRANESPACE_STOP_PYTHON" -B - "$BRANESPACE_STOP_ROOT" "$@" <<'PY'
import argparse
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import time

root = Path(sys.argv[1])
roots = (root, root.parent / "branespace_web", root.parent / "branespace_plugins")
parser = argparse.ArgumentParser(description="Stop this workspace's Branespace development services.")
parser.add_argument("--dry-run", action="store_true", help="Show identified services without stopping them.")
parser.add_argument("--timeout", type=float, default=10, help="Graceful shutdown seconds before SIGKILL (default: 10).")
parser.add_argument("--ports", default="8774,5173,5177,5178,5179,4173,4177,4178,4179,8787,9229,9230",
                    help="Comma-separated TCP ports to verify; unrelated owners are never stopped.")
args = parser.parse_args(sys.argv[2:])
try:
    ports = sorted(set(int(value) for value in args.ports.split(",")))
    if not ports or any(not 1 <= port <= 65535 for port in ports) or not 0 < args.timeout <= 60:
        raise ValueError
except ValueError:
    parser.error("Use valid TCP ports and a timeout greater than 0 and at most 60 seconds.")


def command(argv, allow_empty=False):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=8)
    # lsof may return 1 when some requested ports/PIDs do not exist.
    if result.stderr.strip() or (result.returncode and not (allow_empty and result.returncode == 1)):
        raise RuntimeError("Could not inspect processes with " + argv[0] + "; no clean-state guarantee.")
    return result.stdout


def processes():
    result = {}
    for line in command(["ps", "-axo", "pid=,ppid=,uid=,stat=,lstart=,args="]).splitlines():
        fields = line.strip().split(None, 9)
        if len(fields) != 10:
            continue
        pid, parent, uid, state = fields[:4]
        if "Z" in state:
            continue
        try:
            words = shlex.split(fields[9])
        except ValueError:
            words = []
        result[int(pid)] = {
            "parent": int(parent), "uid": int(uid), "start": tuple(fields[4:9]),
            "args": fields[9], "program": Path(words[0]).name if words else "unknown",
        }
    return result


def working_directories(pids):
    if not pids:
        return {}
    result, pid = {}, None
    output = command(["lsof", "-a", "-p", ",".join(map(str, pids)), "-d", "cwd", "-Fpn"], True)
    for line in output.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            result[pid] = line[1:]
    return result


def service_label(row):
    program, text = row["program"], row["args"]
    if re.fullmatch(r"(?:[Pp]ython(?:\d+(?:\.\d+)*)?|branespace|uv|uvicorn)", program):
        if re.search(r"(?:^|\s)(?:\S*/)?branespace(?:\.app\.cli\.main)?\s+serve(?:\s|$)", text):
            return "Core"
        if "/branespace-oauth-live-debug/run.py" in text:
            return "Core debug launcher"
    if program in {"node", "npm", "sh", "bash", "zsh", "workerd"}:
        vite = re.search(r"(?:^|[/\s])vite(?:\.js)?(?:\s|$)", text)
        if (vite and not re.search(r"vite(?:\.js)?\s+(?:build|optimize)(?:\s|$)", text)) or re.search(
            r"(?:^|[/\s])(?:wrangler(?:\.js)?\s+dev|workerd)(?:\s|$)", text
        ):
            return "Web/Worker development server"
        if re.search(r"\bnpm run (?:dev(?::[a-z-]+)?|preview(?::[a-z-]+)?|serve:production)(?:\s|$)", text):
            return "npm development launcher"
        if program == "node" and re.search(r"(?:^|[/\s])server\.mjs(?:\s|$)", text):
            return "Web Shell server"
    return None


def same_process(row, saved):
    return row is not None and row["start"] == saved["start"] and row["uid"] == saved["uid"]


def listeners():
    result, pid = [], None
    output = command(["lsof", "-nP", *["-iTCP:" + str(p) for p in ports], "-sTCP:LISTEN", "-Fpn"], True)
    for line in output.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            result.append((pid, line[1:]))
    return sorted(set(result))


def main():
    initial = processes()
    ancestors, pid = set(), os.getpid()
    while pid in initial and pid not in ancestors:
        ancestors.add(pid)
        pid = initial[pid]["parent"]
    candidates = {pid: service_label(row) for pid, row in initial.items()
                  if row["uid"] == os.getuid() and pid not in ancestors and service_label(row)}
    cwds = working_directories(candidates)
    services = {}
    for pid, label in candidates.items():
        cwd = cwds.get(pid, "")
        if not any(cwd == str(path) or cwd.startswith(str(path) + os.sep) for path in roots):
            continue
        if label == "Web Shell server":
            # Other tools also run files named server.mjs from a project cwd.
            # Also recognize a process started before the source relocation.
            shell_server_paths = {
                root / "shell/web/server.mjs",
                root / "shell/web/serving/server.mjs",
            }
            words = shlex.split(initial[pid]["args"])
            if not any((Path(cwd) / word).resolve() in shell_server_paths
                       for word in words[1:] if word.endswith("server.mjs")):
                continue
        services[pid] = label
    targets = {pid: initial[pid] for pid in services}

    def capture_children(current):
        while True:
            added = {pid: row for pid, row in current.items()
                     if pid not in targets and pid not in ancestors and row["uid"] == os.getuid()
                     and row["parent"] in targets
                     and same_process(current.get(row["parent"]), targets[row["parent"]])}
            if not added:
                return
            targets.update(added)

    def signal_current(pid, sig):
        if same_process(processes().get(pid), targets[pid]):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass

    capture_children(initial)
    for pid, label in sorted(services.items()):
        print(("Would stop" if args.dry_run else "Stopping") + f" {label} (PID {pid})", flush=True)
    if not services:
        print("No matching Branespace development services found.", flush=True)
    if args.dry_run:
        print(f"Dry run: {len(targets)} service/worker processes identified; nothing stopped.")
        for pid, address in listeners():
            print(f"Listening: {address} (PID {pid})")
        return 0

    # Stop the outer npm/server launchers first, giving them time to drain/reap workers.
    for pid in services:
        if initial[pid]["parent"] not in targets:
            signal_current(pid, signal.SIGTERM)
    deadline = time.monotonic() + args.timeout
    while targets:
        current = processes()
        capture_children(current)
        remaining = [pid for pid, saved in targets.items() if same_process(current.get(pid), saved)]
        if not remaining or time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    remaining = [pid for pid, saved in targets.items() if same_process(processes().get(pid), saved)]
    if remaining:
        print(f"Grace period ended; stopping {len(remaining)} remaining service/worker processes.", flush=True)
        for pid in remaining:
            signal_current(pid, signal.SIGKILL)
        time.sleep(0.3)
    current = processes()
    remaining = [pid for pid, saved in targets.items() if same_process(current.get(pid), saved)]
    occupied = listeners()
    if remaining or occupied:
        if remaining:
            print("Processes still present: " + ", ".join(map(str, remaining)), file=sys.stderr)
        for pid, address in occupied:
            print(f"Port still occupied: {address} (PID {pid}); owner was not forcibly selected by port.", file=sys.stderr)
        print("Not ready to restart. Inspect the remaining owner(s).", file=sys.stderr)
        return 1
    print("Branespace development services stopped. Verified free TCP ports: " + ", ".join(map(str, ports)))
    return 0


try:
    sys.exit(main())
except (RuntimeError, OSError, subprocess.TimeoutExpired):
    print("Process inspection or shutdown failed. Recheck the services and ports before restarting.", file=sys.stderr)
    sys.exit(1)
PY
