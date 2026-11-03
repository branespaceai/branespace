"""Host-captured management scope and exact forget coordinates."""

from dataclasses import dataclass

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryForgetAction

from .corpus_controller import _SelectedMemoryTransactionController
from .corpus_view import unavailable
from .dtos import MemoryProviderDatabaseSessionMode as Mode


class _ManagerView:
    __slots__ = ("__dispatch",)

    def __init__(self, dispatch):
        self.__dispatch = dispatch

    def query_items(self, *, before=None, limit=51):
        return self.__dispatch("query_items", before=before, limit=limit)

    def forget_state(self):
        return self.__dispatch("forget_state")

    def record_forget(self, *, outcome):
        return self.__dispatch("record_forget", outcome=outcome)

    def __repr__(self):
        return "<scoped Memory manager transaction>"


class SelectedMemoryManagerController(_SelectedMemoryTransactionController):
    _view_type = _ManagerView

    def __init__(
        self, *, binding, storage_provider, require_authority, require_session_authority=None
    ):
        if type(binding) is not MemoryManagerOperationBinding:
            raise unavailable()
        self._binding = binding
        super().__init__(
            storage_provider=storage_provider,
            mode=Mode.READ if binding.action is None else Mode.WRITE,
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        )

    def _dispatch(self, session, scope, action, **kwargs):
        binding = self._binding
        if action == "query_items" and binding.action is None:
            return session.memory_corpus.query_items(plugin_id=binding.plugin_id, **kwargs)
        if binding.action is None or action not in {"forget_state", "record_forget"}:
            raise unavailable()
        return getattr(session.memory_corpus, action)(
            owner=binding.owner, action=binding.action, scope=scope, **kwargs
        )


@dataclass(frozen=True, slots=True, repr=False)
class MemoryManagerOperationBinding:
    plugin_id: str
    capability_name: str
    operation_binding_digest: str
    owner: MemoryCorpusOwner | None
    action: MemoryForgetAction | None

    def open(self, prepared, *, require_authority, require_session_authority=None):
        if (
            self.plugin_id != prepared.binding.provider_plugin_id
            or self.capability_name != prepared.binding.capability_name
            or self.operation_binding_digest != prepared.binding.operation_binding_digest
            or (
                self.capability_name == MEMORY_ITEMS_QUERY_CAPABILITY_NAME
                and (self.owner is not None or self.action is not None)
            )
            or (
                self.capability_name == MEMORY_ITEM_FORGET_CAPABILITY_NAME
                and (
                    type(self.owner) is not MemoryCorpusOwner
                    or self.owner.plugin_id != self.plugin_id
                    or type(self.action) is not MemoryForgetAction
                )
            )
            or self.capability_name
            not in {MEMORY_ITEMS_QUERY_CAPABILITY_NAME, MEMORY_ITEM_FORGET_CAPABILITY_NAME}
        ):
            raise unavailable()
        return SelectedMemoryManagerController(
            binding=self,
            storage_provider=runtime_storage_provider(
                prepared._app_home, prepared._mounted_runtime.loading_result
            ),
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        ).__enter__()


def manager_corpus_binding(prepared, request):
    owner, action = None, None
    if type(request) is MemoryItemForgetRequest:
        request.__post_init__()
        payload = request.payload
        owner = MemoryCorpusOwner(prepared.binding.provider_plugin_id, payload["memory_scope_id"])
        action = MemoryForgetAction(
            payload["action_id"], payload["memory_id"], payload["expected_revision"]
        )
        capability = MEMORY_ITEM_FORGET_CAPABILITY_NAME
    elif type(request) is MemoryItemsQueryRequest:
        request.__post_init__()
        capability = MEMORY_ITEMS_QUERY_CAPABILITY_NAME
    else:
        raise unavailable()
    if prepared.binding.capability_name != capability:
        raise unavailable()
    return MemoryManagerOperationBinding(
        prepared.binding.provider_plugin_id,
        capability,
        prepared.binding.operation_binding_digest,
        owner,
        action,
    )
