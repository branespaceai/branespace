"""Content-free source coordinates for physical-resource admission diagnostics."""

import re
import sys
from pathlib import Path
from types import ModuleType

_CORE_ROOT = Path(__file__).resolve().parents[4]
_HOST_MODULE = re.compile(r"branespace(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_HOST_OPERATIONS = ("branespace.app.", "branespace.kernel.", "branespace.surfaces.")


def host_site(frame) -> str | None:
    """Identify code from a loaded Core module without reading source text or locals."""
    namespace = frame.f_globals
    name = namespace.get("__name__")
    if type(name) is not str or len(name) > 256 or _HOST_MODULE.fullmatch(name) is None:
        return None
    module = sys.modules.get(name)
    if type(module) is not ModuleType or vars(module) is not namespace:
        return None
    filename = frame.f_code.co_filename
    if namespace.get("__file__") != filename:
        return None
    relative_name = name.removeprefix("branespace.")
    source = _CORE_ROOT.joinpath(*relative_name.split("."))
    if Path(filename) not in {source.with_suffix(".py"), source / "__init__.py"}:
        return None
    line = frame.f_lineno
    if type(line) is not int or not 1 <= line <= 1_000_000:
        return None
    return f"{relative_name}:{line}"


def acquisition_site() -> str:
    """Prefer the nearest host operation, then its storage caller, then the adapter entry."""
    storage = entry = None
    frame = None
    try:
        frame = sys._getframe(1)
        for _ in range(64):
            if frame is None:
                break
            name = frame.f_globals.get("__name__")
            if type(name) is str:
                if name.startswith(_HOST_OPERATIONS):
                    if site := host_site(frame):
                        return site
                elif name.startswith("branespace.data_layer.") and not name.startswith(__package__):
                    if name.endswith(".database.connection"):
                        if entry is None:
                            entry = host_site(frame)
                    elif storage is None:
                        storage = host_site(frame)
            frame = frame.f_back
    except BaseException:
        # Audit hooks can deny frame inspection. Admission still proceeds normally.
        pass
    finally:
        del frame
    return storage or entry or "unavailable"
