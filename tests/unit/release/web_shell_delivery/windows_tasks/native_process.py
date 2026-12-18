"""Isolated ordinary Windows process fixtures. Callers own their shutdown protocol."""

import queue
import subprocess
import sys
import threading
from pathlib import Path

import branespace


def command(code, *arguments):
    root = str(Path(branespace.__file__).resolve().parent.parent)
    script = "import sys;sys.path.insert(0,sys.argv[1]);" + code
    return [sys.executable, "-I", "-B", "-c", script, root, *map(str, arguments)]


def start(arguments, *, stdin=subprocess.PIPE):
    return subprocess.Popen(
        arguments, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )


def reader(process):
    lines = queue.Queue()
    thread = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
    thread.start()
    return lines, thread


def line(process):
    lines, thread = reader(process)
    value = lines.get(timeout=15).strip()
    thread.join(1)
    return value
