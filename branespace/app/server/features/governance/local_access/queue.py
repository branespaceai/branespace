"""Retained origin dispatcher for explicit, session-bound managed queue Resume."""

import asyncio
from contextlib import suppress

from branespace.app.runtime.managed.client import ManagedClientError
from branespace.app.runtime.managed.queue import ManagedQueueClient
from branespace.app.services.agents.runs.managed.contracts import managed_input_operation_id
from branespace.app.services.agents.runs.managed.local_send import inspect_managed_operation
from branespace.app.services.agents.runs.managed.queue_origin import prepare_managed_input
from branespace.app.services.governance.identity.local_nodes import (
    prepared_credential,
    read_active_local_node_binding,
)
from branespace.app.services.governance.identity.session_arms import ManagedQueueBinding
from branespace.app.services.governance.managed_access.node_credentials import (
    node_bearer_for_target,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.surfaces.http.features.governance.managed_conversations.contracts import (
    LocalManagedConversationError,
)

from .conversations import AppManagedConversationEndpoint


class AppManagedQueueEndpoint:
    """Canonical intent stays remote; only arms/tasks and attempt custody are local."""

    def __init__(
        self,
        *,
        home,
        shell_origin,
        sessions,
        mounted_runtime,
        plugin_source_roots,
        storage_provider,
        vault=None,
    ):
        if storage_provider is None:
            raise TypeError("Managed queue composition requires selected storage.")
        self._storage_provider = storage_provider
        self._home, self._origin, self._sessions = home, shell_origin, sessions
        self._mounted, self._roots = mounted_runtime, tuple(plugin_source_roots)
        self._vault = default_secret_vault_registry() if vault is None else vault
        self._arms, self._workers = {}, {}
        self._capacity = asyncio.Semaphore(4)
        self._closed = False

    def accepts_origin(self, origin):
        return self._origin is not None and origin == self._origin

    def _open(self):
        if self._closed:
            raise LocalManagedConversationError()

    @staticmethod
    def _failure(error):
        if isinstance(error, ManagedClientError) and error.code == "conflict":
            raise LocalManagedConversationError("conflict") from None
        AppManagedConversationEndpoint._failure(error)

    def _state(self, key):
        return self._sessions.queue_state(context_id=key[0], conversation_id=key[1])

    def _disarm(self, key, expected=None):
        arm = self._arms.get(key)
        if arm is not None and (expected is None or arm is expected):
            self._sessions.disarm_queue(arm)
            self._arms.pop(key, None)

    def _require_promotion(self, key, arm):
        if self._closed or self._arms.get(key) is not arm or not self._sessions.is_armed(arm):
            raise ManagedClientError("authentication_required")

    def _node_supplier(self, context, node):
        def authorization():
            current = read_active_local_node_binding(
                home=self._home, context=context, storage_provider=self._storage_provider
            )
            if current != node:
                raise LocalManagedConversationError("authentication_required")
            prepared = prepared_credential(current)
            return node_bearer_for_target(
                vault=self._vault, prepared=prepared, target=prepared.registration.target
            ).reveal()

        return authorization

    async def _client(self, lease, *, node=False):
        if not node:
            return ManagedQueueClient(lease.client, contextual=True), None
        binding = await asyncio.to_thread(
            read_active_local_node_binding,
            home=self._home,
            context=lease.context,
            storage_provider=self._storage_provider,
        )
        return ManagedQueueClient(
            lease.client,
            contextual=True,
            node_authorization=self._node_supplier(lease.context, binding),
            node_id=binding.node_id,
            node_revision=binding.node_revision,
        ), binding

    async def query(self, *, context_id, conversation_id):
        self._open()
        try:
            async with self._sessions.lease(context_id) as lease:
                client, _ = await self._client(lease)
                result = (await client.list(conversation_id)).model_dump(mode="json")
                for item in result["inputs"]:
                    operation_id = managed_input_operation_id(item["input_id"])
                    custody = await asyncio.to_thread(
                        inspect_managed_operation,
                        home=self._home,
                        storage_provider=self._storage_provider,
                        context_id=context_id,
                        operation_id=operation_id,
                    )
                    item["operation_id"] = operation_id
                    item["local_custody"] = (
                        None
                        if custody is None
                        else {
                            "custody_id": custody.custody_id,
                            "revision": custody.revision,
                            "custody_state": custody.custody_state,
                            "engine_entered": custody.engine_entered,
                            "unknown_phases": list(custody.unknown_phases),
                            "turn_id": None
                            if custody.assignment is None
                            else custody.assignment.origin.turn_id,
                        }
                    )
            return {**result, "runtime": self._state((context_id, conversation_id))}
        except Exception as error:
            self._failure(error)

    async def _operation(self, context_id, method, *, node=False, **values):
        self._open()
        try:
            async with self._sessions.lease(context_id) as lease:
                client, _ = await self._client(lease, node=node)
                result = await getattr(client, method)(**values)
            return result.model_dump(mode="json")
        except Exception as error:
            self._failure(error)

    async def detail(self, *, context_id, conversation_id, input_id):
        return await self._operation(
            context_id, "detail", conversation_id=conversation_id, input_id=input_id
        )

    async def recipient(self, *, context_id, conversation_id, preset_id, preset_revision):
        return await self._operation(
            context_id,
            "recipient",
            conversation_id=conversation_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
        )

    async def enqueue(
        self,
        *,
        context_id,
        conversation_id,
        input_id,
        preset_id,
        preset_revision,
        text_blocks,
        attachments=(),
        attachment_egress_confirmed=False,
        attachment_recipient_digest=None,
    ):
        return await self._operation(
            context_id,
            "enqueue",
            node=True,
            conversation_id=conversation_id,
            input_id=input_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            text_blocks=text_blocks,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            attachment_recipient_digest=attachment_recipient_digest,
        )

    async def edit(self, *, context_id, conversation_id, input_id, expected_revision, text_blocks):
        return await self._operation(
            context_id,
            "edit",
            conversation_id=conversation_id,
            input_id=input_id,
            expected_revision=expected_revision,
            text_blocks=text_blocks,
        )

    async def reorder(self, *, context_id, conversation_id, input_id, expected_revision, direction):
        return await self._operation(
            context_id,
            "reorder",
            conversation_id=conversation_id,
            input_id=input_id,
            expected_revision=expected_revision,
            direction=direction,
        )

    async def remove(self, *, context_id, conversation_id, input_id, expected_revision):
        return await self._operation(
            context_id,
            "remove",
            conversation_id=conversation_id,
            input_id=input_id,
            expected_revision=expected_revision,
        )

    async def control(self, *, context_id, conversation_id, expected_revision, paused):
        self._open()
        key = (context_id, conversation_id)
        # A failed, cancelled or unknown control request cannot leave the prior
        # arm running. A fresh successful Resume is the only way to arm again.
        self._disarm(key)
        try:
            async with self._sessions.lease(context_id) as lease:
                client, node = await self._client(lease, node=paused is False)
                result = await client.control(
                    conversation_id, expected_revision=expected_revision, paused=paused
                )
            if paused is False:
                binding = ManagedQueueBinding(
                    conversation_id,
                    node.binding_id,
                    node.revision,
                    node.node_id,
                    node.node_revision,
                    result.node.enrollment_event_id,
                    result.control.revision,
                )
                arm = await self._sessions.arm_queue(lease, binding=binding)
                self._arms[key] = arm
                self._start(key)
            return {**result.model_dump(mode="json"), "runtime": self._state(key)}
        except Exception as error:
            self._disarm(key)
            self._failure(error)

    def _start(self, key):
        if self._closed or key in self._workers or key not in self._arms:
            return
        arm = self._arms[key]
        if not self._sessions.is_armed(arm):
            self._disarm(key, arm)
            return
        task = asyncio.create_task(self._run(key, arm))
        self._workers[key] = task

        def settled(done):
            if self._workers.get(key) is done:
                self._workers.pop(key)
            if not done.cancelled():
                done.exception()  # No request or credential enters a task traceback log.
            if self._arms.get(key) is not arm:
                self._start(key)  # An explicit replacement Resume owns its own arm.

        task.add_done_callback(settled)

    async def _run(self, key, arm):
        try:
            while not self._closed and self._arms.get(key) is arm and self._sessions.is_armed(arm):
                async with self._capacity:
                    if self._closed or self._arms.get(key) is not arm:
                        break
                    async with self._sessions.claim_queue(arm) as claim:
                        await self._step(key, arm, claim)
                if self._arms.get(key) is arm:
                    await asyncio.sleep(0.5)
        except Exception:
            # Exact operation custody is inspected through the protected local
            # route; background failures never log the request or its secrets.
            self._disarm(key, arm)
        finally:
            self._disarm(key, arm)

    async def _step(self, key, arm, claim):
        client = ManagedQueueClient(claim.client, contextual=True)
        page = await client.list(key[1])
        self._require_promotion(key, arm)
        if page.control.paused or page.control.revision != arm.binding.control_revision:
            self._disarm(key, arm)
            return
        if page.active_turn_id is not None:
            return
        if not page.inputs:
            return  # An explicitly resumed empty queue may receive later input.
        head = min(page.inputs, key=lambda item: (item.position, item.input_id))
        if (
            head.state != "pending"
            or head.node_id != arm.binding.node_id
            or head.enrollment_event_id != arm.binding.enrollment_event_id
        ):
            self._disarm(key, arm)
            return
        detail = await client.detail(key[1], head.input_id)
        self._require_promotion(key, arm)
        if detail.input != head:
            self._disarm(key, arm)
            return
        node = await asyncio.to_thread(
            read_active_local_node_binding,
            home=self._home,
            context=claim.context,
            storage_provider=self._storage_provider,
        )
        self._require_promotion(key, arm)
        if (node.binding_id, node.revision, node.node_id, node.node_revision) != (
            arm.binding.origin_binding_id,
            arm.binding.origin_binding_revision,
            arm.binding.node_id,
            arm.binding.node_revision,
        ):
            self._disarm(key, arm)
            return
        prepared = None
        accepted = False
        try:
            prepared = await asyncio.to_thread(
                prepare_managed_input,
                home=self._home,
                storage_provider=self._storage_provider,
                context=claim.context,
                node_binding=node,
                detail=detail,
                control_revision=page.control.revision,
                enrollment_event_id=arm.binding.enrollment_event_id,
                vault=self._vault,
            )
            client = ManagedQueueClient(
                claim.client,
                contextual=True,
                node_authorization=prepared.node_authorization,
                node_id=node.node_id,
                node_revision=node.node_revision,
                new_work_guard=lambda: self._require_promotion(key, arm),
            )
            self._require_promotion(key, arm)
            response = await client.promote(
                key[1], head.input_id, payload=prepared.promotion_payload()
            )
            accepted = True
            summary, _custody = await asyncio.to_thread(
                prepared.finish,
                response.accepted,
                home=self._home,
                vault=self._vault,
                mounted_runtime=self._mounted,
                plugin_source_roots=self._roots,
            )
            if summary["state"] != "completed":
                self._disarm(key, arm)
                # The service reconciles terminal failure with its own canonical
                # turn facts. It does not trust this local summary as evidence.
                # Losing authentication for this subsequent inspection cannot
                # make an acknowledged terminal result uncertain again.
                with suppress(Exception):
                    await client.list(key[1])
        except Exception as error:
            self._disarm(key, arm)
            unknown = (
                accepted
                or isinstance(error, TransactionOutcomeUnknownError)
                or (isinstance(error, ManagedClientError) and error.code == "outcome_unknown")
            )
            if prepared is not None:
                if unknown:
                    # Prepared custody still fences replay if recording the
                    # more precise transport observation is itself unavailable.
                    with suppress(Exception):
                        await asyncio.to_thread(prepared.observe_unknown)
                # A failed CAS/network hold is not projected as a remote hold.
                with suppress(Exception):
                    await client.hold(
                        key[1],
                        head.input_id,
                        expected_revision=head.revision,
                        reason="acceptance_unknown" if unknown else "prepared_refused",
                    )
            raise

    async def close(self):
        self._closed = True
        for key in tuple(self._arms):
            self._disarm(key)
        if self._workers:
            # Accepted work and evidence settle before the shared human owner is
            # forgotten. No cancellation or replay claim is made about effects.
            await asyncio.gather(*tuple(self._workers.values()), return_exceptions=True)
