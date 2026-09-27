"""Content-free diagnostics for failed Run boundaries."""

import logging
from contextlib import suppress
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_CORE_PREFIX = str(Path(__file__).resolve().parents[7]) + "/"


def report_run_failure(*, turn_id=None, challenge_id=None, run_id=None, stage, error=None):
    """Keep bounded host locations without exception prose, locals or plugin paths."""
    with suppress(Exception):
        if stage not in {
            "roles",
            "submission",
            "context",
            "initial",
            "consumption",
            "execution",
            "initialization",
            "credential_preparation",
            "artifact_approval",
        }:
            return
        sites, seen = [], set()
        current = error
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
            trace = current.__traceback__
            while trace is not None:
                filename = trace.tb_frame.f_code.co_filename
                if filename.startswith(_CORE_PREFIX):
                    module = filename[len(_CORE_PREFIX) :].removesuffix(".py").replace("/", ".")
                    site = f"{module}:{trace.tb_lineno}"
                    if site not in sites:
                        sites.append(site)
                trace = trace.tb_next
            current = current.__cause__ or current.__context__
        _LOGGER.warning(
            "agent_run_failure turn=%s challenge=%s stage=%s run=%s host_sites=%s",
            turn_id,
            challenge_id,
            stage,
            run_id,
            ",".join(sites[-16:]) or "unavailable",
        )
