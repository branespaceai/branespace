"""Canonical, conversation-owned snapshots from successfully settled typed tools."""

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.objects import StoredObject
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.invocations import ToolInvocationRecord


class PluginViewResultStore(Protocol):
    def capture(
        self,
        *,
        scope: TransactionScope,
        principal_scope: PrincipalScope,
        expected: ToolInvocationRecord,
        view: Mapping[str, Any],
        binding: SavedToolBinding,
        stored: StoredObject,
    ) -> Event | None:
        """Atomically retain exact settlement/graph provenance in the supplied writer.

        The conversation must belong to the principal. Standalone Runs produce
        no capture. Exact duplicates return the original fact; conflicts fail.
        The caller publishes the exact bytes through StructuredContentStore,
        bound to the returned result brane, in this same writer transaction.
        This port retains provenance; it grants no file-store authority.
        """
        ...

    def read(
        self, *, principal_scope: PrincipalScope, conversation_id: str, result_id: str | None = None
    ) -> tuple[Event, ...]:
        """Read up to 32 newest canonical captures within the caller's snapshot.

        A missing or out-of-scope parent returns no rows, without reading captures.
        Validate private scope first. Require each capture's exact
        result brane and provenance relation. This grants no live tool authority.
        """
        ...
