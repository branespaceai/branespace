"""Compose current human authority with private service-volume material."""

import time
from datetime import UTC, datetime
from uuid import UUID

from branespace.app.services.artifacts.commands import (
    _require_core_artifacts_source_contract,
    validate_artifact_content,
    validate_artifact_display_name,
    validate_artifact_media_type,
)
from branespace.app.services.artifacts.private import (
    import_private_artifact,
    inspect_private_import,
    read_private_artifact,
)
from branespace.app.services.governance.managed_access.admission import execute_managed_human
from branespace.app.services.governance.managed_access.config import ManagedAuthenticationError
from branespace.kernel.domain.governance.managed_identity import ManagedIdentityDenied
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.governance.managed_access import (
    MANAGED_ARTIFACT_CONTRACT,
    ManagedEndpointError,
)
from branespace.kernel.ports.substrate.namespace import ManagedRuntimeHandle
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class ManagedArtifactApplication:
    def __init__(
        self,
        *,
        storage: ConversationStorageProvider,
        namespace: ManagedRuntimeHandle,
        authentication,
        objects,
        plugin_source_roots,
        clock=time.time,
    ):
        self._roots = tuple(plugin_source_roots)
        self._storage = storage
        self._namespace = namespace
        self._authentication = authentication
        self._objects = objects
        self._clock = clock

    def check_upload(self, **authority):
        # Preflight authorizes no later write: upload admission is repeated after
        # the bounded request body arrives, with no SQL transaction across I/O.
        self._execute(
            lambda session, scope, principal: _require_core_artifacts_source_contract(self._roots),
            **authority,
        )

    def import_artifact(self, *, operation_id, content, display_name, media_type, **authority):
        self._uuid(operation_id)
        try:
            content = validate_artifact_content(content)
            display_name = validate_artifact_display_name(display_name)
            media_type = validate_artifact_media_type(media_type)
        except ValueError, TypeError, RuntimeError:
            raise ManagedEndpointError("invalid_request") from None

        def import_current(session, scope, principal):
            _require_core_artifacts_source_contract(self._roots)
            return import_private_artifact(
                session=session,
                scope=scope,
                principal=principal,
                stamp=self._namespace.stamp,
                objects=self._objects,
                now=datetime.fromtimestamp(self._clock(), UTC),
                operation_id=operation_id,
                content=content,
                display_name=display_name,
                media_type=media_type,
            )

        return self._execute(import_current, **authority)

    def inspect_import(self, *, operation_id, **authority):
        self._uuid(operation_id)
        return self._execute(
            lambda session, scope, principal: inspect_private_import(
                session=session,
                scope=scope,
                principal=principal,
                stamp=self._namespace.stamp,
                objects=self._objects,
                operation_id=operation_id,
            ),
            **authority,
        )

    def read_content(self, *, artifact_id, version_id, **authority):
        self._uuid(artifact_id)
        self._uuid(version_id)
        return self._execute(
            lambda session, scope, principal: read_private_artifact(
                session=session,
                scope=scope,
                principal=principal,
                objects=self._objects,
                artifact_id=artifact_id,
                version_id=version_id,
            ),
            **authority,
        )

    def _execute(self, operation, *, authorization, contract, store_id, history_id):
        try:
            return execute_managed_human(
                storage=self._storage,
                namespace=self._namespace,
                authentication=self._authentication,
                clock=self._clock,
                authorization=authorization,
                contract=contract,
                expected_contract=MANAGED_ARTIFACT_CONTRACT,
                store_id=store_id,
                history_id=history_id,
                operation=lambda session, scope, membership, _proof: operation(
                    session, scope, membership.principal_scope
                ),
            )
        except ManagedEndpointError:
            raise
        except ManagedAuthenticationError:
            raise ManagedEndpointError("authentication_required") from None
        except ManagedIdentityDenied:
            raise ManagedEndpointError("membership_required") from None
        except TransactionOutcomeUnknownError:
            raise ManagedEndpointError("outcome_unknown") from None
        except Exception:
            raise ManagedEndpointError("unavailable") from None

    @staticmethod
    def _uuid(value):
        try:
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise ManagedEndpointError("invalid_request") from None
