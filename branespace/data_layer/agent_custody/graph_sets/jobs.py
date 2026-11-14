"""Indexed Job candidates; complete native rows still face the existing decoder."""

from branespace.kernel.domain.extensions.runtime import RuntimeValidationError, require_non_empty
from branespace.kernel.ports.extensions.runtime import RuntimeReadError

from .read import _equal, _rows


def read_agent_jobs(connection, *, job_type, invocation_id, limit, offset, dialect):
    job_type = require_non_empty("job_type", job_type)
    invocation_id = require_non_empty("invocation_id", invocation_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeValidationError("runtime job page limit is invalid.")
    if type(offset) is not int or not 0 <= offset < 2**63:
        raise RuntimeValidationError("runtime job offset is invalid.")
    if len(invocation_id.encode("utf-8")) > 512:
        # Invalid oversized parent metadata keeps the original diagnostic path.
        return NotImplemented
    bind = (lambda key: ":" + key) if dialect in ("sqlite", "oracle") else lambda key: f"%({key})s"
    parameters = dict(invocation_id=invocation_id, page_limit=limit, page_offset=offset)
    if dialect in ("oracle", "mysql", "sqlserver"):
        from hashlib import sha256

        parameters["type_key"] = sha256(job_type.encode("utf-8")).digest()
        kind_match = "j.job_type_key=" + bind("type_key")
    else:
        parameters["job_type"] = job_type
        kind_match = _equal("j.job_type", bind("job_type"), dialect)
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    query = (
        "SELECT j.* FROM (SELECT DISTINCT job_id FROM agent_job_invocations WHERE "
        + _equal("invocation_id", bind("invocation_id"), dialect)
        + " OR invocation_id='?') wanted " + join + " jobs j ON j.id=wanted.job_id WHERE "
        + kind_match + " ORDER BY j.created_at,j.id"
    )
    query += (" OFFSET " + bind("page_offset") + " ROWS FETCH NEXT " + bind("page_limit") + " ROWS ONLY"
              if dialect in ("oracle", "sqlserver") else
              " LIMIT " + bind("page_limit") + " OFFSET " + bind("page_offset"))
    records = _rows(connection, query, parameters, dialect)
    if any(record["job_type"] != job_type for record in records):
        raise RuntimeReadError("runtime job type index is inconsistent.")
    return records
