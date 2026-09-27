"""Content-free local diagnostics for relevance maintenance and exact recovery."""

import logging
from contextlib import suppress
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import DatabaseSessionError

_LOGGER = logging.getLogger(__name__)
_CORE_PREFIX = str(Path(__file__).resolve().parents[4]) + "/"


def failure_evidence(error: Exception) -> tuple[str, str, str]:
    """Return bounded, content-free host evidence for relevance failure owners."""
    sites, families, database_errors, seen = [], [], [], set()
    current = error
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        if type(current) is DatabaseSessionError and current.sqlite_error_name is not None:
            database_errors.append(f"{current.sqlite_error_name}:{current.sqlite_error_code}")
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
            code = trace.tb_frame.f_code
            if code.co_filename.startswith(_CORE_PREFIX):
                # Module identities distinguish the many commands.py and
                # queries.py files without exposing installation paths.
                module = code.co_filename[len(_CORE_PREFIX) :].removesuffix(".py")
                site = f"{module.replace('/', '.')}:{trace.tb_lineno}"
                if site not in sites:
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
