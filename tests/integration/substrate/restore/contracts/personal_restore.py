"""Native personal restore must preserve permanent deletions."""

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.kernel.domain.governance.identity import PrincipalScope
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


def require_permanent_deletion_hidden(case):
    def service():
        return AgentSessionService(
            app_home=case.home,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            storage_provider=select_core_storage(
                case.home, vault=case.vault
            ).conversation_storage(),
        )

    arguments = dict(command_origin="local.cli", authority_scope="test:restore")
    doomed = service().create_session(**arguments, idempotency_key="create").session.session_id
    case.create()
    service().archive_session(**arguments, session_id=doomed, idempotency_key="archive")
    service().delete_archived_session(**arguments, session_id=doomed, idempotency_key="delete")
    case.apply(case.prepare())
    with (
        select_core_storage(case.home, vault=case.vault)
        .conversation_storage()
        .session(readonly=True) as session,
        session.read_snapshot(),
    ):
        identity = session.local_identity.read()
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        case.assertIsNone(session.conversations.get_private_session(doomed, scope))
        case.assertIsNone(session.ownership.get_owned(doomed, scope))
