"""Content-free exception locations for the private worker failure channel.

Only closed exception families and numeric source coordinates cross IPC. Plugin
coordinates refer to the already bound runtime artifact paths; they are hints,
never lifecycle, settlement or permission evidence.
"""

import logging
import os
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.agent_worker.diagnostic_capture import failure_diagnostic_extra
from branespace.kernel.ports.substrate.storage import storage_error_identity

_LOGGER = logging.getLogger(__name__)
_CORE_ROOT = Path(__file__).resolve().parents[3]
_CORE_PREFIX = str(_CORE_ROOT) + os.sep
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


def capture_host_exception_families(error):
    """Retain only fixed exception ancestry, without user-defined class names."""
    families, seen = [], set()
    current = error
    for _ in range(8):
        if not isinstance(current, BaseException) or id(current) in seen:
            break
        seen.add(id(current))
        families.append(
            next(kind.__name__ for kind in _EXCEPTION_TYPES if isinstance(current, kind))
        )
        current = current.__cause__ or current.__context__
    return ",".join(families) or "unavailable"


def capture_host_failure(error):
    """Collect closed database codes and host locations, never exception content."""
    sites, database_errors, seen = [], [], set()
    current = error
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        identity = storage_error_identity(current)
        if identity is not None:
            name, code = identity
            diagnostic = name if code is None else f"{name}:{code}"
            if diagnostic not in database_errors:
                database_errors.append(diagnostic)
        trace = current.__traceback__
        for _ in range(64):
            if trace is None:
                break
            filename = trace.tb_frame.f_code.co_filename
            if filename.startswith(_CORE_PREFIX):
                module = filename[len(_CORE_PREFIX) :].removesuffix(".py")
                module = module.replace("/", ".").replace("\\", ".")
                site = f"{module}:{trace.tb_lineno}"
                if site not in sites:
                    sites.append(site)
            trace = trace.tb_next
        current = current.__cause__ or current.__context__
    return ",".join(sites[-16:]) or "unavailable", ",".join(database_errors) or "unavailable"


def report_host_failure(*, run_id, error, worker_operation=None):
    """Parent-side diagnostics never import services or alter worker settlement."""
    with suppress(BaseException):
        sites, database_errors = capture_host_failure(error)
        operation = (
            worker_operation
            if type(worker_operation) is str
            and worker_operation
            in {
                "seal_base",
                "seal_transient",
                "skill_catalog",
                "skill_read",
                "memory_recall",
                "model_inference",
                "computer_execution",
                "image_generation",
                "web_search",
            }
            else "unavailable"
        )
        _LOGGER.warning(
            "agent_worker_host_failure stage=execution run=%s "
            "host_sites=%s database_errors=%s worker_operation=%s",
            run_id,
            sites,
            database_errors,
            operation,
            extra=failure_diagnostic_extra(
                "worker_host",
                run_id=run_id,
                host_sites=sites,
                database_errors=database_errors,
                worker_operation=operation,
                exception_families=capture_host_exception_families(error),
            ),
        )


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
            extra=failure_diagnostic_extra(
                "worker",
                run_id=affinity.run_id,
                reason=reason,
                exception_families=",".join(exceptions),
                worker_sites=",".join(locations) or "unavailable",
            ),
        )
