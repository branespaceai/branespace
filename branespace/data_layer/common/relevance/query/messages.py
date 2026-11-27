"""Exact message and conversation sets inside the existing disclosure snapshot."""

from branespace.data_layer.common.relevance.current.material import TextMaterialComponents
from branespace.data_layer.common.transactions.fact_readers import (
    MAX_FACT_ROWS,
    FactComponents,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryMessageFacts,
    RelevanceQueryMessageRequest,
)


def read_relevance_query_messages(session, request, *, dialect):
    if type(request) is not RelevanceQueryMessageRequest:
        raise ValueError("Query message sets require exact selectors.")
    request = detached(request)
    request.__post_init__()
    session.require_coherent_read()
    session._require_read_participants()
    session.require_observed_history(request.history)
    components = getattr(session, "_fact_components", None)
    if components is None:
        components = installed_fact_components(dialect)
    if type(components) is not FactComponents or components.dialect != dialect:
        raise ValueError("Query message facts belong to another native adapter.")
    material = TextMaterialComponents(dialect)
    conversations = (request.focus_conversation_id,)
    parts = (components.identity_parts(), *material.parts(request, conversation_ids=conversations))
    sql, values = statement(parts, dialect=dialect, maximum_rows=MAX_FACT_ROWS)
    rows = components.read(session._connection, sql, values)
    identity_rows, material_rows = [], []
    for row in rows:
        if row["record_role"].startswith("identity_"):
            identity_rows.append(row)
        elif row["record_role"] in {
            "material_message",
            "material_conversation",
            "material_exclusion",
        }:
            material_rows.append(row)
        else:
            raise ValueError("Query message facts returned an unrequested owner.")
    identity = components.identity_decode(tuple(identity_rows))
    messages, owned = material.decode_rows(
        session._connection,
        tuple(material_rows),
        request,
        identity,
        components,
        conversation_ids=conversations,
    )
    result = RelevanceQueryMessageFacts(
        request,
        tuple(messages[key] for key in sorted(messages)),
        tuple(owned[key] for key in sorted(owned)),
    )
    session.require_coherent_read()
    session._require_read_participants()
    return detached(result)
