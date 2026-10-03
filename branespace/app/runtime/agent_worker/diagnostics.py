"""Content-free exception locations for the private worker failure channel.

Only closed exception families and numeric source coordinates cross IPC. Plugin
coordinates refer to the already bound runtime artifact paths; they are hints,
never lifecycle, settlement or permission evidence.
"""

import logging
from contextlib import suppress
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_CORE_ROOT = Path(__file__).resolve().parents[3]
_CORE_PATHS = (
    "app/runtime/agent_worker/context.py",
    "app/runtime/agent_worker/_context_values.py",
    "app/services/agents/tools/execution/worker_context.py",
    "app/services/agents/tools/execution/protocol.py",
    "plugin_api/runtime/agent_tool_execution_context_v1/unified.py",
    "kernel/domain/tools/agent/execution/worker_values.py",
)
_CORE_FILES = {str(_CORE_ROOT / path): index for index, path in enumerate(_CORE_PATHS)}
_EXCEPTION_TYPES = (
    ValueError,
    TypeError,
    RuntimeError,
    KeyError,
    AttributeError,
    ImportError,
    AssertionError,
    OSError,
    BaseException,
)
_EXCEPTION_NAMES = frozenset(item.__name__ for item in _EXCEPTION_TYPES)


def capture_worker_failure(error, *, artifact_paths, code_artifact_paths):
    """Never inspect exception text, source lines, locals, or arbitrary filenames."""
    result = {"exceptions": [], "sites": []}
    with suppress(BaseException):
        sources = {
            code: artifact_paths.index(path)
            for code, path in code_artifact_paths
            if path in artifact_paths
        }
        current, seen = error, set()
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
            family = next(kind.__name__ for kind in _EXCEPTION_TYPES if isinstance(current, kind))
            result["exceptions"].append(family)
            trace = current.__traceback__
            for _ in range(64):
                if trace is None:
                    break
                code = trace.tb_frame.f_code
                site = None
                if code in sources:
                    site = ["plugin", sources[code], trace.tb_lineno]
                elif code.co_filename in _CORE_FILES:
                    site = ["core", _CORE_FILES[code.co_filename], trace.tb_lineno]
                if site is not None and site not in result["sites"]:
                    result["sites"].append(site)
                trace = trace.tb_next
            current = current.__cause__ or current.__context__
        result["sites"] = result["sites"][-16:]
    return result


def report_worker_failure(*, identity, affinity, reason, diagnostics):
    """Diagnostic failure cannot change the existing worker failure classification."""
    with suppress(BaseException):
        if type(diagnostics) is not dict or set(diagnostics) != {"exceptions", "sites"}:
            return
        exceptions, sites = diagnostics["exceptions"], diagnostics["sites"]
        if (
            type(exceptions) is not list
            or not 0 < len(exceptions) <= 8
            or any(type(item) is not str or item not in _EXCEPTION_NAMES for item in exceptions)
            or type(sites) is not list
            or len(sites) > 16
        ):
            return
        locations = []
        for site in sites:
            if type(site) is not list or len(site) != 3:
                return
            owner, index, line = site
            if (
                owner not in ("core", "plugin")
                or type(index) is not int
                or type(line) is not int
                or not 1 <= line <= 1_000_000
            ):
                return
            paths = _CORE_PATHS if owner == "core" else identity.runtime_artifact_paths
            if not 0 <= index < len(paths):
                return
            # Plugin slots are resolved against the exact bound artifact, avoiding
            # any child-provided path, module name or exception message in logs.
            locations.append(f"{owner}[{index}]:{line}")
        _LOGGER.warning(
            "agent_worker_failure run=%s reason=%s exception_families=%s worker_sites=%s",
            affinity.run_id,
            reason,
            ",".join(exceptions),
            ",".join(locations) or "unavailable",
        )
