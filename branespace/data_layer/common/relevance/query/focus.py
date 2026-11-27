"""Fresh completed-focus scalars after canonical private conversation proof."""

from branespace.data_layer.common.relevance.current.material import TextMaterialComponents
from branespace.data_layer.common.transactions.fact_readers import MAX_FACT_ROWS
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import fixed_read_boundary
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_AUTHORITY_ID
from branespace.kernel.domain.substrate.feedback import CONTEXT_USEFULNESS
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceCompletedFocusFacts,
    RelevanceCompletedFocusRequest,
    RelevanceQueryMessageRequest,
)

from .authority import _query_fact_owner, _read_admitted_parts


def acquire_relevance_completed_focus(provider, request, *, dialect):
    if type(request) is not RelevanceCompletedFocusRequest:
        raise ValueError("Completed focus requires exact selectors.")
    request = detached(request)
    request.__post_init__()
    with (
        _query_fact_owner(provider, request.history, dialect=dialect, snapshot=True) as (
            session,
            components,
        ),
        fixed_read_boundary(session, dialect),
    ):
        session.require_coherent_read()
        _, identity_rows = _read_admitted_parts(
            session, request.history, components, (components.identity_parts(),)
        )
        identity = components.identity_decode(identity_rows)
        if identity is None:
            raise CoreStorageUnavailable("Personal relevance source authority is unavailable.")
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        selected = RelevanceQueryMessageRequest(
            request.history, principal, request.conversation_id, ()
        )
        material = TextMaterialComponents(dialect)
        conversations = (request.conversation_id,)
        sql, values = statement(
            material.parts(selected, conversation_ids=conversations),
            dialect=dialect,
            maximum_rows=MAX_FACT_ROWS,
        )
        rows = components.read(session._connection, sql, values)
        _, owned = material.decode_rows(
            session._connection,
            rows,
            selected,
            identity,
            components,
            conversation_ids=conversations,
        )
        ownership = owned.get(request.conversation_id)
        if ownership is None:
            raise CoreStorageUnavailable("Personal relevance conversation is unavailable.")
        # Preserve the original deny-before-source-work ordering. These are the
        # existing native readers, in the same snapshot as the authority proof.
        count, revision = session.relevance_messages.focus_revision(request.conversation_id)
        feedback = session.feedback.context_revision(
            actor_id="local.node.operator",
            authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
            brane_id=request.conversation_id,
            kind=CONTEXT_USEFULNESS,
        )
        result = RelevanceCompletedFocusFacts(
            request, identity, ownership, count, revision, feedback
        )
        session.require_coherent_read()
    return detached(result)
