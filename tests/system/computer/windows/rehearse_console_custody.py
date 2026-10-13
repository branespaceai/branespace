"""Opt-in native console rejection and restoration checks. No command executes."""

from __future__ import annotations

import argparse
import subprocess
import sys
import threading

from branespace.app.runtime.computer import execution_terminal as terminal
from branespace.app.runtime.computer_windows.console_api import WindowsConsoleApi


def rehearse():
    api = WindowsConsoleApi()
    identity = api.identity()
    modes = tuple(api.mode(handle) for handle in identity[1])
    rejected = """
from branespace.app.runtime.computer import execution_terminal as terminal
try:
    session = terminal.open_local_computer_execution_controlling_terminal()
except terminal.ComputerExecutionControllingTerminalUnavailableError:
    raise SystemExit(0)
session.close()
raise SystemExit(1)
"""
    for stream in ("stdin", "stdout", "stderr"):
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", rejected],
            **{stream: subprocess.DEVNULL},
            timeout=5,
            check=False,
        )
        assert result.returncode == 0, f"redirected {stream} was not rejected"
    interrupted = threading.Event()
    timer = threading.Timer(0.2, interrupted.set)
    try:
        with terminal.open_local_computer_execution_controlling_terminal() as session:
            timer.start()
            try:
                session.present_and_confirm_prepared(
                    display_bytes=b"Cancellation fixture: do not type; cancels automatically.\n",
                    expected_phrase=b"execute fixture",
                    interruption_event=interrupted,
                )
            except terminal.ComputerExecutionControllingTerminalInterruptedError:
                pass
            else:
                raise AssertionError("interruption was not observed")
    finally:
        timer.cancel()
        timer.join()
    assert api.identity() == identity
    assert tuple(api.mode(handle) for handle in identity[1]) == modes
    with terminal.open_local_computer_execution_controlling_terminal() as session:
        matched = session.present_and_confirm_prepared(
            display_bytes=b"Rejection fixture: type deny and press Enter. No command will execute.\n",
            expected_phrase=b"execute fixture",
        )
    assert matched is False, "an incorrect phrase was accepted"
    assert api.identity() == identity
    assert tuple(api.mode(handle) for handle in identity[1]) == modes
    print(
        "NATIVE_CONSOLE_CUSTODY_OK: three redirects, interruption, wrong phrase, mode restoration"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interactive", action="store_true", required=True)
    parser.parse_args()
    rehearse()
