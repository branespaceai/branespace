"""Keyed, content-free corpus watermarks in one caller-owned statement."""

from importlib import import_module

from branespace.data_layer.common.agent_custody.graph_sets.read import _rows
from branespace.kernel.domain.substrate.events import require_non_empty


def read_watermarks(connection, *, dialect, event_types, feedback_event_type, projection_job_type):
    values = {
        f"kind_{index}": require_non_empty("event_type", kind)
        for index, kind in enumerate(event_types)
    }
    bind = (
        (lambda name: ":" + name) if dialect in {"sqlite", "oracle"} else lambda name: f"%({name})s"
    )
    selected = (
        "event_type IN (" + ",".join(bind(name) for name in values) + ")" if values else "1=0"
    )
    values.update(
        feedback=require_non_empty("feedback_event_type", feedback_event_type),
        job_type=require_non_empty("projection_job_type", projection_job_type),
    )
    job = "job_type=" + bind("job_type")
    if dialect in {"oracle", "mysql", "sqlserver"}:
        native = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")
        values["job_type_key"] = native._type_key(values["job_type"])
        exact = {
            "oracle": "DBMS_LOB.COMPARE(job_type,:job_type)=0",
            "mysql": "STRCMP(job_type,%(job_type)s)=0",
            "sqlserver": "CONVERT(varbinary(max),job_type)=CONVERT(varbinary(max),%(job_type)s)",
        }[dialect]
        job = "job_type_key=" + bind("job_type_key") + " AND " + exact
    sql = (
        "SELECT COALESCE((SELECT MAX(sequence) FROM event_type_heads WHERE "
        + selected
        + "),0) AS corpus_revision,COALESCE((SELECT sequence FROM event_type_heads WHERE event_type="
        + bind("feedback")
        + "),0) AS feedback_revision,COALESCE((SELECT "
        + ("TOP (1) " if dialect == "sqlserver" else "")
        + "sequence FROM job_event_heads WHERE "
        + job
        + " ORDER BY sequence DESC"
        + (
            ""
            if dialect == "sqlserver"
            else " FETCH FIRST 1 ROWS ONLY"
            if dialect == "oracle"
            else " LIMIT 1"
        )
        + "),0) AS projection_revision"
        + (" FROM dual" if dialect == "oracle" else "")
    )
    if dialect == "oracle":
        native = import_module("branespace.data_layer.oracle.database.statements")
        result = native.row(connection, sql, values, clob_parameters=("job_type",))
    else:
        (result,) = _rows(connection, sql, values, dialect)
    non_feedback = max(int(result["corpus_revision"]), int(result["projection_revision"]))
    return max(non_feedback, int(result["feedback_revision"])), non_feedback
