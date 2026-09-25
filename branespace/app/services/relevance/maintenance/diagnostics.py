"""Safe local diagnostics for failures whose exact operation must be recovered."""

import logging
from contextlib import suppress
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_CORE_PREFIX = str(Path(__file__).resolve().parents[4]) + "/"


def report_worker_failure(record, error: Exception) -> None:
    """Keep host code locations, never exception prose, locals or provider paths.

    Receipt recovery remains the only source of outcome proof. These console
    diagnostics explain where it became necessary; they do not classify an
    effect or authorize a retry. Logging must never interfere with recovery.
    """

    with suppress(Exception):
        sites = []
        seen = set()
        current = error
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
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
        operation = record.inflight_operation
        _LOGGER.warning(
            "indexing_receipt_recovery_required job=%s operation=%s host_sites=%s",
            record.job_id,
            None if operation is None else operation.operation_id,
            ",".join(sites[-16:]) or "unavailable",
        )
