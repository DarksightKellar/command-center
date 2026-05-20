#!/usr/bin/env python3
"""Watchdog: ensure the Command Center dashboard server is running.

For use as a cron job (no_agent=true, schedule: every 1m).
Checks if the server is listening on its port. If not, starts it.
Uses a PID file to prevent duplicate instances.

Empty stdout = server is running (silent tick).
Non-empty stdout = server was started or there was a problem.
"""

import os
import subprocess
import sys
import time

PORT = int(os.environ.get("COMMAND_CENTER_PORT", "8765"))
PROJECT_DIR = os.path.expanduser("~/projects/command-center")
PID_FILE = os.path.expanduser("~/.hermes/state/command-center-server.pid")
PYTHON = os.path.join(PROJECT_DIR, ".venv/bin/python")
RUN_SCRIPT = os.path.join(PROJECT_DIR, "run.py")


def is_port_listening(port: int) -> bool:
    """Check if something is listening on the port."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        try:
            s.connect(("127.0.0.1", port))
            return True
        except (ConnectionRefusedError, OSError):
            return False


def read_pid() -> int | None:
    """Read the PID file, return None if missing or stale."""
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        # Check if the process is still alive
        os.kill(pid, 0)
        return pid
    except (FileNotFoundError, ValueError, OSError):
        return None


def write_pid(pid: int) -> None:
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(pid))


def main() -> None:
    # Already running?
    if is_port_listening(PORT):
        return  # Silent — nothing to do

    # Stale PID?
    stale_pid = read_pid()
    if stale_pid:
        try:
            os.kill(stale_pid, 9)
        except OSError:
            pass
        try:
            os.remove(PID_FILE)
        except OSError:
            pass

    # Start the server
    try:
        proc = subprocess.Popen(
            [PYTHON, RUN_SCRIPT],
            cwd=PROJECT_DIR,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # Detach from cron
        )
        write_pid(proc.pid)
        time.sleep(2)

        if is_port_listening(PORT):
            print(f"Command Center server started (PID {proc.pid})")
        else:
            print(f"Command Center server process spawned (PID {proc.pid}) but not yet listening")
    except Exception as e:
        print(f"Failed to start Command Center server: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
