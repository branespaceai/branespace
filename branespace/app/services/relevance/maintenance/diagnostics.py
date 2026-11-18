"""Content-free local diagnostics for relevance maintenance and exact recovery."""

import logging
import re
import sys
from contextlib import suppress
from pathlib import Path
from types import ModuleType

from branespace.kernel.ports.substrate.storage import storage_error_identity

_LOGGER = logging.getLogger(__name__)
_CORE_ROOT = Path(__file__).resolve().parents[4]
_CORE_PREFIX = str(_CORE_ROOT) + "/"
_HOST_MODULE = re.compile(r"branespace(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


def _host_site(trace) -> str | None:
    """Identify an actual loaded host namespace, never an arbitrary traceback path."""
    namespace = trace.tb_frame.f_globals
    name = namespace.get("__name__")
    if type(name) is not str or len(name) > 256 or _HOST_MODULE.fullmatch(name) is None:
        return None
    module = sys.modules.get(name)
    if type(module) is not ModuleType or vars(module) is not namespace:
        return None
    filename = trace.tb_frame.f_code.co_filename
    if namespace.get("__file__") != filename:
        return None
    relative_name = name.removeprefix("branespace.")
    source = _CORE_ROOT.joinpath(*relative_name.split("."))
    if Path(filename) not in {source.with_suffix(".py"), source / "__init__.py"}:
        return None
    line = trace.tb_lineno
    if type(line) is not int or not 1 <= line <= 1_000_000:
        return None
    return f"{relative_name}:{line}"


def failure_evidence(error: Exception) -> tuple[str, str, str]:
    """Return bounded, content-free host evidence for relevance failure owners."""
    sites, families, database_errors, seen = [], [], [], set()
    current = error
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        database_identity = storage_error_identity(current)
        if database_identity is not None:
            name, code = database_identity
            label = name if code is None else f"{name}:{code}"
            if label not in database_errors:
                database_errors.append(label)
        # Never print arbitrary exception class names: plugins may define them
        # from private data. These fixed builtin families are diagnostic only.
        families.append(
            next(
                (
                    kind.__name__
                    for kind in (
                        TimeoutError,
                        FileNotFoundError,
                        PermissionError,
                        ConnectionError,
                        OSError,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                        LookupError,
                        ArithmeticError,
                        AssertionError,
                        RuntimeError,
                        Exception,
                        BaseException,
                    )
                    if isinstance(current, kind)
                ),
                "unavailable",
            )
        )
        trace = current.__traceback__
        while trace is not None:
            site = _host_site(trace)
            if site is not None and site not in sites:
                sites.append(site)
            trace = trace.tb_next
        current = current.__cause__ or current.__context__
    return (
        ",".join(families) or "unavailable",
        ",".join(sites[-16:]) or "unavailable",
        ",".join(database_errors) or "unavailable",
    )


def report_worker_failure(record, error: Exception) -> None:
    """Keep host code locations, never exception prose, locals or provider paths.

    Receipt recovery remains the only source of outcome proof. These console
    diagnostics explain where it became necessary; they do not classify an
    effect or authorize a retry. Logging must never interfere with recovery.
    """

    with suppress(Exception):
        _, sites, database_errors = failure_evidence(error)
        operation = record.inflight_operation
        _LOGGER.warning(
            "indexing_receipt_recovery_required job=%s operation=%s host_sites=%s database_errors=%s",
            record.job_id,
            None if operation is None else operation.operation_id,
            sites,
            database_errors,
        )


def report_maintenance_failure(record, error: Exception, *, stage: str) -> None:
    """Observe unexpected host failures without changing durable recovery rules."""
    with suppress(Exception):
        if stage not in {
            "select",
            "read_job",
            "recovery_check",
            "authority",
            "acquire",
            "drive",
            "settle_receipt",
            "recover_receipt",
            "report_resolution",
            "automatic_retirement",
        }:
            return
        families, sites, database_errors = failure_evidence(error)
        operation = None if record is None else record.inflight_operation
        _LOGGER.warning(
            "indexing_maintenance_failure job=%s operation=%s stage=%s "
            "exception_families=%s host_sites=%s database_errors=%s",
            None if record is None else record.job_id,
            None if operation is None else operation.operation_id,
            stage,
            families,
            sites,
            database_errors,
        )
