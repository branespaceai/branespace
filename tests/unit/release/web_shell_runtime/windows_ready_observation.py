"""Sample the installed Core child's code locations in a disposable Windows readiness run."""

import json
import runpy
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

FILENAME = "fixture-core-ready-samples.jsonl"


def record(path, **fields):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(fields) + "\n")


def sample_child(path):
    owner = threading.get_ident()
    started = time.monotonic()

    def sample():
        for _ in range(16):
            time.sleep(2)
            frame = sys._current_frames()[owner]
            stack = []
            while frame:
                module = frame.f_globals.get("__name__", "")
                if isinstance(module, str) and all(
                    word.isidentifier() for word in module.split(".")
                ):
                    function = frame.f_code.co_name
                    location = [
                        module,
                        function if function.isidentifier() else "module",
                        frame.f_lineno,
                    ]
                    stack.append(location)
                frame = frame.f_back
            record(path, child_seconds=round(time.monotonic() - started, 2), stack=stack[:60])

    record(path, child_started=True)
    threading.Thread(target=sample, daemon=True).start()


@contextmanager
def observe_startup(home):
    from branespace.app.runtime.web_shell import processes, supervisor

    original_popen = processes._popen
    original_read = supervisor.receive_core_ready_v2_frame
    path = home / FILENAME
    process = None

    def spawn(command, **kwargs):
        nonlocal process
        if command[1:6] != [
            "-I",
            "-B",
            "-m",
            "branespace.app.runtime.web_shell.supervisor",
            "--core-child",
        ]:
            return original_popen(command, **kwargs)
        fixture_command = [*command[:3], __file__, str(path), *command[5:]]
        process = original_popen(fixture_command, **kwargs)
        return process

    def wait_for_ready(*args, **kwargs):
        start = time.monotonic()
        try:
            return original_read(*args, **kwargs)
        finally:
            record(
                path,
                wait_seconds=round(time.monotonic() - start, 2),
                core_return_code=process.poll(),
            )

    with (
        patch.object(processes, "_popen", new=spawn),
        patch.object(supervisor, "receive_core_ready_v2_frame", new=wait_for_ready),
    ):
        yield


def report(home):
    path = home / FILENAME
    if not path.is_file():
        print("fixture-core-ready-samples: no observations", file=sys.stderr)
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            entry = json.loads(line)
            if "stack" in entry:
                stack = entry["stack"]
                # Limit printed stacks to code locations; never include arguments or local values.
                context = [row for row in stack if row[0].startswith("branespace.")]
                entry["stack"] = stack[:3] + [row for row in context[:8] if row not in stack[:3]]
            print("fixture-core-ready-sample " + json.dumps(entry), file=sys.stderr, flush=True)


if __name__ == "__main__":
    output = Path(sys.argv.pop(1))
    sample_child(output)
    runpy.run_module(
        "branespace.app.runtime.web_shell.supervisor", run_name="__main__", alter_sys=True
    )
