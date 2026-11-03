"""One local Shell consumer of a joined service; canonical conversations stay remote."""

import asyncio

from branespace.app.services.governance.identity.local_nodes import read_active_local_node_binding
from branespace.app.services.governance.identity.settlement import ManagedUpdateCustody
from branespace.app.services.governance.identity.storage import capture_origin_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.surfaces.http.features.governance.managed_conversations.contracts import (
    LocalManagedConversationError,
)


class AppManagedConversationEndpoint:
    def __init__(
        self,
        *,
        home,
        shell_origin,
        sessions,
        mounted_runtime,
        plugin_source_roots,
        vault=None,
        storage_provider=None,
    ):
        self._home, self._origin, self._sessions = home, shell_origin, sessions
        self._mounted, self._roots = mounted_runtime, tuple(plugin_source_roots)
        self._vault = default_secret_vault_registry() if vault is None else vault
        self._tasks = set()
        self._active_contexts = set()
        self._closed = False
        self._updates = ManagedUpdateCustody(
            busy=lambda: bool(self._tasks), closing=lambda: self._closed
        )
        self._storage_provider, self._owned_storage = capture_origin_storage(home, storage_provider)

    def pause_for_update(self) -> object:
        return self._updates.pause_for_update()

    def update_pause_settled(self, hold: object) -> bool:
        return self._updates.update_pause_settled(hold)

    def resume_after_update(self, hold: object) -> None:
        self._updates.resume_after_update(hold)

    def accepts_origin(self, origin):
        return self._origin is not None and origin == self._origin

    @staticmethod
    def _failure(error):
        from branespace.app.services.agents.runs.managed.custody import (
            LocalOriginCustodyUnavailable,
        )
        from branespace.app.services.governance.identity.human_sessions import (
            ManagedHumanSessionError,
        )
        from branespace.app.services.governance.managed_access.node_credentials import (
            NodeCredentialCustodyUnknown,
        )

        if isinstance(error, LocalManagedConversationError):
            raise error
        if isinstance(error, TransactionOutcomeUnknownError | NodeCredentialCustodyUnknown):
            code = "outcome_unknown"
        elif isinstance(error, ManagedHumanSessionError):
            code = "authentication_required"
        elif isinstance(error, LocalOriginCustodyUnavailable):
            code = "inspection_required"
        else:
            code = getattr(error, "code", "unavailable")
            if code not in {"authentication_required", "outcome_unknown"}:
                code = "unavailable"
        raise LocalManagedConversationError(code) from None

    def _open(self):
        if self._closed:
            raise LocalManagedConversationError()

    async def _metadata(self, context_id, method, **values):
        self._open()
        try:
            async with self._sessions.lease(context_id) as lease:
                result = await getattr(lease.client, method)(**values)
            # The human owner checks its exact entry and current context/profile
            # on successful lease exit before this materialized value is released.
            if isinstance(result, tuple):
                return {"conversations": [value.model_dump(mode="json") for value in result]}
            if isinstance(result, bytes):
                return result
            return result.model_dump(mode="json")
        except Exception as error:
            self._failure(error)

    async def check_artifact_upload(self, *, context_id):
        self._open()
        try:
            async with self._sessions.lease(context_id):
                pass
        except Exception as error:
            self._failure(error)

    async def import_artifact(self, *, context_id, **values):
        return await self._metadata(context_id, "import_artifact", **values)

    async def inspect_artifact_import(self, *, context_id, operation_id):
        return await self._metadata(
            context_id, "inspect_artifact_import", operation_id=operation_id
        )

    async def artifact_content(self, *, context_id, artifact_id, version_id):
        return await self._metadata(
            context_id, "artifact_content", artifact_id=artifact_id, version_id=version_id
        )

    async def query(self, *, context_id, limit, include_archived=False):
        return await self._metadata(
            context_id, "list_conversations", limit=limit, include_archived=include_archived
        )

    async def create(self, *, context_id, operation_id):
        return await self._metadata(context_id, "create_conversation", idempotency_key=operation_id)

    async def get(self, *, context_id, conversation_id):
        return await self._metadata(context_id, "get_conversation", conversation_id=conversation_id)

    async def history(self, *, context_id, conversation_id, before_sequence=None):
        return await self._metadata(
            context_id,
            "conversation_history",
            conversation_id=conversation_id,
            before_sequence=before_sequence,
        )

    async def rename(self, *, context_id, conversation_id, title, operation_id):
        return await self._metadata(
            context_id,
            "rename_conversation",
            conversation_id=conversation_id,
            title=title,
            idempotency_key=operation_id,
        )

    async def archive(self, *, context_id, conversation_id, operation_id):
        return await self._metadata(
            context_id,
            "archive_conversation",
            conversation_id=conversation_id,
            idempotency_key=operation_id,
        )

    async def restore(self, *, context_id, conversation_id, operation_id):
        return await self._metadata(
            context_id,
            "restore_conversation",
            conversation_id=conversation_id,
            idempotency_key=operation_id,
        )

    async def delete(self, *, context_id, conversation_id, operation_id):
        return await self._metadata(
            context_id,
            "delete_conversation",
            conversation_id=conversation_id,
            idempotency_key=operation_id,
        )

    async def presets(self, *, context_id, limit=50, after_preset_id=None):
        return await self._metadata(
            context_id, "list_conversation_presets", limit=limit, after_preset_id=after_preset_id
        )

    async def inspect_operation(self, *, context_id, operation_id):
        from branespace.app.services.agents.runs.managed.local_send import inspect_managed_operation

        self._open()
        try:
            record = await self._updates.run_native(
                inspect_managed_operation,
                home=self._home,
                storage_provider=self._storage_provider,
                context_id=context_id,
                operation_id=operation_id,
            )
            if record is None:
                return {"operation_id": operation_id, "custody": None}
            return {
                "operation_id": operation_id,
                "custody": {
                    "custody_id": record.custody_id,
                    "revision": record.revision,
                    "context_id": record.preparation.context_id,
                    "node_id": record.preparation.binding.node_id,
                    "attempt_id": record.preparation.binding.attempt_id,
                    "custody_state": record.custody_state,
                    "vault_confirmed": record.vault_confirmed,
                    "engine_entered": record.engine_entered,
                    "model_effect_entered": record.model_effect_entered,
                    "unknown_phases": list(record.unknown_phases),
                    "turn_id": None
                    if record.assignment is None
                    else record.assignment.origin.turn_id,
                },
            }
        except Exception as error:
            self._failure(error)

    async def inspect_metadata_operation(
        self, *, context_id, operation_id, action, conversation_id
    ):
        return await self._metadata(
            context_id,
            "inspect_metadata_operation",
            operation_id=operation_id,
            action=action,
            conversation_id=conversation_id,
        )

    async def send(
        self,
        *,
        context_id,
        conversation_id,
        operation_id,
        preset_id,
        preset_revision,
        text_blocks,
        attachments=(),
        attachment_egress_confirmed=False,
        attachment_recipient_digest=None,
    ):
        from branespace.app.services.agents.runs.managed.local_send import send_managed_turn

        self._open()
        try:
            self._updates.require_new_work()
        except RuntimeError:
            raise LocalManagedConversationError("busy") from None
        if context_id in self._active_contexts:
            raise LocalManagedConversationError("busy")
        self._active_contexts.add(context_id)
        task = asyncio.create_task(
            self._send_owned(
                send_managed_turn,
                context_id,
                conversation_id,
                operation_id,
                preset_id,
                preset_revision,
                tuple(text_blocks),
                tuple(AgentSessionTurnAttachment(**item) for item in attachments),
                attachment_egress_confirmed,
                attachment_recipient_digest,
            )
        )
        self._tasks.add(task)

        def settled(done):
            self._tasks.discard(done)
            self._active_contexts.discard(context_id)
            if not done.cancelled():
                done.exception()  # Observe bounded failure even after a disconnected caller.

        task.add_done_callback(settled)
        return await asyncio.shield(task)

    async def _send_owned(
        self,
        sender,
        context_id,
        conversation_id,
        operation_id,
        preset_id,
        preset_revision,
        text_blocks,
        attachments,
        attachment_egress_confirmed,
        attachment_recipient_digest,
    ):
        from branespace.app.services.governance.identity.human_sessions import (
            ManagedHumanSessionError,
        )

        sender_scheduled = False
        try:
            async with self._sessions.lease(context_id) as lease:
                context = lease.context
                node = await self._updates.run_native(
                    read_active_local_node_binding,
                    home=self._home,
                    context=context,
                    storage_provider=self._storage_provider,
                )
                # The actual origin owner performs its own same-transaction
                # context/node checks, local policy and pre-effect custody.
                # Mark before scheduling, not inside the worker: a queued sender
                # may still enter after the human session becomes unavailable.
                sender_scheduled = True
                summary, custody = await self._updates.run_native(
                    sender,
                    home=self._home,
                    storage_provider=self._storage_provider,
                    context=context,
                    node_binding=node,
                    operation_id=operation_id,
                    idempotency_key=operation_id,
                    conversation_id=conversation_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    text_blocks=text_blocks,
                    attachments=attachments,
                    attachment_egress_confirmed=attachment_egress_confirmed,
                    attachment_recipient_digest=attachment_recipient_digest,
                    mounted_runtime=self._mounted,
                    plugin_source_roots=self._roots,
                    vault=self._vault,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
                if summary["state"] == "outcome_unknown":
                    # This is an already-admitted operation's uncertainty, not
                    # a successful private result. Preserve it if sign-out or
                    # revocation happens before the lease's disclosure check.
                    raise LocalManagedConversationError("outcome_unknown")
            return {
                "turn": summary,
                "custody_id": custody.custody_id,
                "custody_state": custody.custody_state,
            }
        except Exception as error:
            if isinstance(error, ManagedHumanSessionError) and not sender_scheduled:
                # Only this HTTP invocation was refused before dispatch. This
                # says nothing about earlier attempts using the same UUID.
                raise LocalManagedConversationError("authentication_required_before_send") from None
            self._failure(error)

    async def close(self):
        self._closed = True
        # No cancellation claim about a dispatched physical effect. Process
        # death remains represented by the origin's unresolved durable custody.
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        await self._updates.close()
        if self._owned_storage is not None:
            self._owned_storage.close()
            self._owned_storage = None
