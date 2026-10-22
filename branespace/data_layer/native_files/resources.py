"""Package resource I/O without the Windows legacy path-length limit.

Only filesystem resource addresses change. Relative resource names, contents and
non-filesystem Traversables keep their identity; this grants no path admission.
No machine policy, package module location or instance-home spelling is changed.
"""

import ntpath
from importlib.resources import files as _files
from pathlib import PureWindowsPath, WindowsPath


def _windows_resource_name(value: str) -> str:
    path = PureWindowsPath(value)
    if not path.is_absolute() or str(path).startswith("\\\\.\\"):
        raise ValueError("Windows package resources require an absolute file path.")
    name = ntpath.normpath(str(path))
    if name.startswith("\\\\?\\"):
        return name
    if name.startswith("\\\\"):
        return "\\\\?\\UNC\\" + name[2:]
    return "\\\\?\\" + name


def files(anchor):
    """Preserve importlib readers; extend only native Windows filesystem paths."""
    root = _files(anchor)
    if isinstance(root, WindowsPath):
        return WindowsPath(_windows_resource_name(str(root.absolute())))
    return root
