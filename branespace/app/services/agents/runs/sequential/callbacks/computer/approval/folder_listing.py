"""Encode an anchored directory listing in the existing trusted POSIX argv contract.

Only the fixed program receives a folder grant. The provider runs the complete
reviewed argument vector, under its existing deadline, output and process limits.
"""

from __future__ import annotations

# The path is always a separate argument. Directory-relative no-follow opens
# pin the directory before ls sees ".". No file contents enter command output.
_LIST_DIRECTORY = """import os, sys
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
fd = os.open("/", flags)
try:
    for part in sys.argv[-1].split("/")[1:]:
        child = os.open(part, flags, dir_fd=fd)
        os.close(fd)
        fd = child
    os.fchdir(fd)
except OSError:
    sys.exit("The selected directory could not be opened without following links.")
finally:
    os.close(fd)
os.execv("/bin/ls", ["/bin/ls", *sys.argv[1:-1], "."])
"""
_PREFIX = ("/usr/bin/python3", "-I", "-S", "-B", "-c", _LIST_DIRECTORY)


def canonical_folder_path(path):
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or any(part in ("", ".", "..") for part in path.split("/")[1:])
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
    ):
        return None
    return path


def _list_options(arguments):
    return all(
        isinstance(item, str)
        and 1 < len(item) <= 12
        and item[0] == "-"
        and all(option in "1aAbphlrSt" for option in item[1:])
        for item in arguments
    )


def guarded_listing_request(request):
    if request.get("executable") != "/usr/bin/env":
        return request
    args = request.get("arguments")
    if (
        not isinstance(args, (list, tuple))
        or not 2 <= len(args) <= 8
        or args[0] not in ("ls", "/bin/ls")
    ):
        return request
    options = args[1:-1]
    if options and options[-1] == "--":
        options = options[:-1]
    operand = args[-1]
    path = canonical_folder_path(operand.rstrip("/") if isinstance(operand, str) else operand)
    if path is None or not _list_options(options):
        return request
    return {**request, "arguments": [*_PREFIX, *options, path]}


def reviewed_listing_folder(request):
    args = tuple(request["arguments"])
    if (
        request["executable"] != "/usr/bin/env"
        or args[: len(_PREFIX)] != _PREFIX
        or not 1 <= len(args) - len(_PREFIX) <= 7
        or not _list_options(args[len(_PREFIX) : -1])
    ):
        return None
    return canonical_folder_path(args[-1])


def folder_contains(root, path):
    return canonical_folder_path(path) is not None and (path == root or path.startswith(root + "/"))
