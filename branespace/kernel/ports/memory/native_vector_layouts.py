"""Host-only preparation of selected-database Memory vector layouts.

A live Observe intent or acquired rebuild Job binds the exact target. This port accepts no SQL,
credential, source path or ranking policy, and grants no authority to a plugin.
Preparing a table is not index readiness, vector publication or promotion.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import require_identifier

if TYPE_CHECKING:
    from .native_initial_layouts import (
        MemoryInitialVectorLayoutReceipt,
        MemoryInitialVectorLayoutRequest,
    )


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorLayoutRequest:
    job_id: str
    authorization_digest: str
    acquisition_generation: int
    target_generation_pin: str

    def __post_init__(self):
        try:
            valid_id = type(self.job_id) is str and str(UUID(self.job_id)) == self.job_id
            require_identifier(self.target_generation_pin)
        except ValueError, TypeError, AttributeError, RuntimeError:
            valid_id = False
        if (
            not valid_id
            or type(self.authorization_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.authorization_digest) is None
            or type(self.acquisition_generation) is not int
            or not 1 <= self.acquisition_generation < 2**53
        ):
            raise CoreStorageUnavailable("Memory native layout request is invalid.")


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorLayoutReceipt:
    job_id: str
    request_digest: str
    completion_event_id: str


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorIndexReceipt:
    """Physical index construction; promotion still belongs to the rebuild owner."""

    job_id: str
    request_digest: str
    completion_event_id: str


class MemoryNativeVectorLayoutProvisioner(Protocol):
    def prepare_initial_layout(
        self, request: MemoryInitialVectorLayoutRequest
    ) -> MemoryInitialVectorLayoutReceipt:
        """Prepare native storage before the first atomic retained publication.

        Host composition supplies the live Observe intent and exact successful
        embedding space. This neither invokes a model nor publishes Memory data.
        """
        ...

    def prepare_rebuild_layout(
        self, request: MemoryNativeVectorLayoutRequest
    ) -> MemoryNativeVectorLayoutReceipt:
        """Prepare/reconcile the exact acquired Job's unpopulated shadow layout.

        Dimensions and ownership are resolved from the selected database and
        matched against Job authority. Lost acknowledgements retain DDL intent;
        absence after an entered step never authorizes an automatic retry.
        """
        ...

    def build_rebuild_index(
        self, request: MemoryNativeVectorLayoutRequest
    ) -> MemoryNativeVectorIndexReceipt:
        """Build/reconcile the prepared, ready shadow generation's admitted index.

        This cannot select a model, publish content or promote the generation.
        Missing evidence after entered DDL remains unresolved, never replayable.
        """
        ...
