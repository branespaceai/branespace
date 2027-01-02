"""Compose external history exclusion with selected native storage admission."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from branespace.bootstrap.storage.history import CoreHistoryBinding, admitted_history
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import ManagedStorageMaintenance
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)


@dataclass(frozen=True, slots=True)
class HistoryBoundMaintenance:
    binding: CoreHistoryBinding
    native: ManagedStorageMaintenance

    def require_recorded_revision(self) -> None:
        with admitted_history(self.binding):
            self.native.require_recorded_revision()

    def migration_digest(self) -> str:
        return self.native.migration_digest()

    def maintain(
        self, before: CoreStorageRevision, migration_digest: str, *, repair: bool = False
    ) -> int:
        with admitted_history(self.binding):
            return self.native.maintain(before, migration_digest, repair=repair)


@dataclass(frozen=True, slots=True)
class HistoryBoundStorage:
    binding: CoreHistoryBinding
    native: object

    @property
    def expected_history(self):
        return self.binding.admission

    @contextmanager
    def session(self, *, readonly=False, wait_for_locks=True):
        options = {} if wait_for_locks else {"wait_for_locks": False}
        with (
            admitted_history(self.binding),
            self.native.session(readonly=readonly, **options) as session,
        ):
            yield session

    def runtime_catalog_facts(self, *, expected_history=None):
        if expected_history is not None and expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Runtime catalog differs from its admitted history.")
        with admitted_history(self.binding):
            return self.native.runtime_catalog_facts(expected_history=self.binding.admission)

    def runtime_session(self, *, readonly=False):
        return self.session(readonly=readonly)

    @contextmanager
    def phase_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        if expected_history is not None and expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Storage phase differs from its admitted history.")
        with (
            admitted_history(self.binding),
            self.native.phase_session(
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                expected_history=self.binding.admission,
            ) as owner,
        ):
            yield owner

    @contextmanager
    def projection_operation_session(self, request, *, readonly=False, expected_history=None):
        if expected_history is not None and expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Projection operation differs from admitted history.")
        committed = False
        uncertain = None
        try:
            with admitted_history(self.binding):
                try:
                    with self.native.projection_operation_session(
                        request, readonly=readonly, expected_history=self.binding.admission
                    ) as acquired:
                        yield acquired
                except (TransactionOutcomeUnknownError, TransactionCommittedCleanupError) as error:
                    # An outer close failure must not mask native commit or rollback evidence.
                    uncertain = error
                    raise
                committed = not readonly
        except BaseException as error:
            if isinstance(uncertain, TransactionOutcomeUnknownError):
                if error is uncertain:
                    raise
                raise uncertain from uncertain.__cause__
            if committed or uncertain is not None:
                raise TransactionOutcomeUnknownError(
                    "Projection operation cleanup is unconfirmed."
                ) from (uncertain if uncertain is not None else error)
            raise

    @contextmanager
    def projection_query_session(
        self, *, generation, authorization_digest, vector_space, expected_history
    ):
        with (
            admitted_history(self.binding),
            self.native.projection_query_session(
                generation=generation,
                authorization_digest=authorization_digest,
                vector_space=vector_space,
                expected_history=expected_history,
            ) as session,
        ):
            yield session

    def preparation_reader(self):
        with admitted_history(self.binding):
            return HistoryBoundPreparationReader(self.binding, self.native.preparation_reader())

    def agent_work_availability(self, *, due_at):
        with admitted_history(self.binding):
            return self.native.agent_work_availability(due_at=due_at)

    def pending_input_work_available(self):
        with admitted_history(self.binding):
            return self.native.pending_input_work_available()

    def context_currentness_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Context facts differ from admitted history.")
        with admitted_history(self.binding):
            return self.native.context_currentness_facts(request)

    def projection_planning_currentness_facts(self, request, *, expected_fixed=None):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Projection planning differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.projection_planning_currentness_facts(
                request,
                expected_fixed=expected_fixed,
            )

    def memory_participant_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Memory facts differ from admitted history.")
        with admitted_history(self.binding):
            return self.native.memory_participant_facts(request)

    def relevance_completed_focus_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Completed focus differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.relevance_completed_focus_facts(request)

    def relevance_query_authority_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Query authority differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.relevance_query_authority_facts(request)

    def permission_admission_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Permission facts differ from admitted history.")
        with admitted_history(self.binding):
            return self.native.permission_admission_facts(request)

    def scoped_admission_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Scoped grants differ from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "scoped_admission_facts", None)
            return NotImplemented if reader is None else reader(request)

    def model_run_admission_facts(self, request, locator):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Model Run differs from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "model_run_admission_facts", None)
            return NotImplemented if reader is None else reader(request, locator)

    def conversation_source_read_facts(self, request, sources):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Conversation sources differ from admitted history.")
        with admitted_history(self.binding):
            read = getattr(self.native, "conversation_source_read_facts", None)
            return NotImplemented if read is None else read(request, sources)

    def host_runtime_changes(self, history, cursor):
        if history != self.binding.admission:
            raise CoreStorageUnavailable("Runtime preparation differs from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "host_runtime_changes", None)
            return NotImplemented if reader is None else reader(history, cursor)

    def host_preparation_frontiers(self, history, frontiers):
        if history != self.binding.admission:
            raise CoreStorageUnavailable("Runtime preparation differs from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "host_preparation_frontiers", None)
            return NotImplemented if reader is None else reader(history, frontiers)

    def personal_turn_view_facts(
        self, history, conversation_id, turn_id, profiles, *, include_progress=True
    ):
        if history != self.binding.admission:
            raise CoreStorageUnavailable("Personal turn reader differs from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "personal_turn_view_facts", None)
            return (
                NotImplemented
                if reader is None
                else reader(
                    history, conversation_id, turn_id, profiles, include_progress=include_progress
                )
            )

    def model_disclosure_facts(self, request, context):
        if request.history != self.binding.admission or context.history != self.binding.admission:
            raise CoreStorageUnavailable("Model disclosure differs from admitted history.")
        with admitted_history(self.binding):
            reader = getattr(self.native, "model_disclosure_facts", None)
            return NotImplemented if reader is None else reader(request, context)

    def read_committed_tool_receipt(self, history, identity, *, approval):
        if history != self.binding.admission:
            raise CoreStorageUnavailable("Tool receipt differs from admitted history.")
        read = getattr(self.native, "read_committed_tool_receipt", None)
        if read is None:
            return NotImplemented
        with admitted_history(self.binding):
            return read(history, identity, approval=approval)

    def function_tool_currentness_facts(self, request):
        if request.history != self.binding.admission:
            raise CoreStorageUnavailable("Selected Run facts differ from admitted history.")
        with admitted_history(self.binding):
            return self.native.function_tool_currentness_facts(request)

    @contextmanager
    def managed_conversation_entry(self, request, *, namespace):
        from dataclasses import replace

        if request.expected_history not in (None, self.binding.admission):
            raise CoreStorageUnavailable("Managed entry differs from admitted history.")
        with (
            admitted_history(self.binding),
            self.native.managed_conversation_entry(
                replace(request, expected_history=self.binding.admission), namespace=namespace
            ) as entry,
        ):
            yield entry

    def inspect_managed_conversations(self, request, *, namespace):
        from dataclasses import replace

        if request.expected_history not in (None, self.binding.admission):
            raise CoreStorageUnavailable("Managed metadata differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.inspect_managed_conversations(
                replace(request, expected_history=self.binding.admission), namespace=namespace
            )

    def execute_relevance_query_command(self, command):
        if command.expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Query command differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.execute_relevance_query_command(command)

    def execute_projection_command(self, command):
        if command.expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Projection command differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.execute_projection_command(command)

    def begin_context_operation(self, command, *, expected_history=None):
        if expected_history not in (None, self.binding.admission):
            raise CoreStorageUnavailable("Context begin differs from admitted history.")
        committed = False
        try:
            with admitted_history(self.binding):
                result = self.native.begin_context_operation(
                    command,
                    expected_history=self.binding.admission,
                )
                committed = True
            return result
        except BaseException as error:
            if committed:
                raise TransactionOutcomeUnknownError(
                    "Context begin history cleanup is unconfirmed."
                ) from error
            raise

    def record_context_progress(self, command, *, expected_history=None):
        if expected_history not in (None, self.binding.admission):
            raise CoreStorageUnavailable("Context progress differs from admitted history.")
        committed = False
        try:
            with admitted_history(self.binding):
                result = self.native.record_context_progress(
                    command,
                    expected_history=self.binding.admission,
                )
                committed = True
            return result
        except BaseException as error:
            if committed:
                raise TransactionOutcomeUnknownError(
                    "Context progress history cleanup is unconfirmed."
                ) from error
            raise

    def append_canonical_event(self, command, *, wait_for_locks=True):
        if command.expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Canonical event differs from admitted history.")
        with admitted_history(self.binding):
            return self.native.append_canonical_event(command, wait_for_locks=wait_for_locks)

    def queued_turn_work_available(self):
        with admitted_history(self.binding):
            return self.native.queued_turn_work_available()

    def scheduler_work_availability(self, *, due_at):
        with admitted_history(self.binding):
            return self.native.scheduler_work_availability(due_at=due_at)

    @contextmanager
    def oauth_resource_session(self, *, expected_history):
        if expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Resource owner differs from its admitted history.")
        with ExitStack() as stack:
            with admitted_history(self.binding):
                owner = stack.enter_context(
                    self.native.oauth_resource_session(expected_history=expected_history)
                )
            yield HistoryBoundResourceReadOwner(self.binding, owner)

    @contextmanager
    def oauth_refresh_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        if expected_history is not None and expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Refresh owner differs from its admitted history.")
        with (
            admitted_history(self.binding),
            self.native.oauth_refresh_session(
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                expected_history=self.binding.admission,
            ) as owner,
        ):
            yield owner

    def oauth_refresh_confirmation_reader(self, *, expected_history=None):
        if expected_history is not None and expected_history != self.binding.admission:
            raise CoreStorageUnavailable("Refresh confirmation differs from its admitted history.")
        with admitted_history(self.binding):
            return HistoryBoundRefreshConfirmation(
                self.binding,
                self.native.oauth_refresh_confirmation_reader(
                    expected_history=self.binding.admission,
                ),
            )

    def oauth_source_confirmation_reader(self):
        with admitted_history(self.binding):
            return HistoryBoundRefreshConfirmation(
                self.binding, self.native.oauth_source_confirmation_reader()
            )


@dataclass(frozen=True, slots=True)
class HistoryBoundRefreshConfirmation:
    binding: CoreHistoryBinding
    native: object

    def observe_phase(self, acquire, *, cursor=None):
        with admitted_history(self.binding):
            return self.native.observe_phase(acquire, cursor=cursor)

    def close(self):
        self.native.close()


@dataclass(frozen=True, slots=True)
class HistoryBoundResourceReadOwner:
    binding: CoreHistoryBinding
    native: object

    def read_current(self, request):
        try:
            # The logical owner spans effects; external history custody belongs
            # only to each fixed acquisition and its complete native cleanup.
            with admitted_history(self.binding):
                return self.native.read_current(request)
        except BaseException:
            self.native.close()
            raise

    def close(self):
        self.native.close()

    def execute_command(self, command, *, environment):
        try:
            with admitted_history(self.binding):
                return self.native.execute_command(command, environment=environment)
        except BaseException:
            self.native.close()
            raise

    def discard_retained_facts(self):
        self.native.discard_retained_facts()


@dataclass(frozen=True, slots=True)
class HistoryBoundPreparationReader:
    binding: CoreHistoryBinding
    native: object

    def observe_current(self, *, cursor=None):
        with admitted_history(self.binding):
            return self.native.observe_current(cursor=cursor)

    def observe_phase(self, acquire, *, cursor=None):
        with admitted_history(self.binding):
            return self.native.observe_phase(acquire, cursor=cursor)

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        with admitted_history(self.binding):
            return self.native.read(cursor=cursor, max_events=max_events, runtime_only=runtime_only)

    def read_runtime_history(
        self,
        *,
        cursor,
        event_types,
        event_source,
        plugin_id,
        current_manifest_digest,
        limit,
        include_scoped=False,
        current_fallback_runtime_artifact_revision=None,
    ):
        with admitted_history(self.binding):
            return self.native.read_runtime_history(
                cursor=cursor,
                event_types=event_types,
                event_source=event_source,
                plugin_id=plugin_id,
                current_manifest_digest=current_manifest_digest,
                limit=limit,
                include_scoped=include_scoped,
                current_fallback_runtime_artifact_revision=current_fallback_runtime_artifact_revision,
            )

    def close(self):
        self.native.close()


@dataclass(frozen=True, slots=True)
class HistoryBoundNamespace:
    binding: CoreHistoryBinding
    native: object

    def provision(self):
        with admitted_history(self.binding):
            return self.native.provision()

    def provision_runtime_access(self):
        with admitted_history(self.binding):
            return self.native.provision_runtime_access()

    def start_service(self):
        with admitted_history(self.binding):
            return HistoryBoundHandle(self.binding, self.native.start_service())

    def operator_admission(self):
        with admitted_history(self.binding):
            return HistoryBoundHandle(self.binding, self.native.operator_admission())

    def drain(self):
        with admitted_history(self.binding):
            return self.native.drain()

    def resume_after_drain(self):
        with admitted_history(self.binding):
            return self.native.resume_after_drain()

    def inspect(self):
        with admitted_history(self.binding):
            return self.native.inspect()

    @contextmanager
    def maintenance(self, *, repair=False):
        with admitted_history(self.binding), self.native.maintenance(repair=repair) as session:
            yield session


@dataclass(frozen=True, slots=True)
class HistoryBoundHandle:
    binding: CoreHistoryBinding
    native: object

    @property
    def stamp(self):
        return self.native.stamp

    @contextmanager
    def admission(self, session):
        with admitted_history(self.binding), self.native.admission(session):
            yield

    def validate_transaction(self, session, scope):
        with admitted_history(self.binding):
            return self.native.validate_transaction(session, scope)

    def close(self):
        # Closing custody is permitted even after its authority has been withdrawn.
        self.native.close()


# The two admission operations below retain the external anchor while lending
# their exact native reader. Other startup or preparation callers have their
# own provider identity requirements.
_SCOPED_HISTORY_READERS = (
    HistoryBoundStorage.scoped_admission_facts,
    HistoryBoundStorage.model_disclosure_facts,
    HistoryBoundStorage.model_run_admission_facts,
)
_HISTORY_PHASE_READER = HistoryBoundStorage.phase_session


def has_native_phase_reader(provider):
    """Match the original external anchor and the selected phase it actually opens."""
    from branespace.app.runtime.storage.selection import initial_preparation_provider_original

    if type(provider) is HistoryBoundStorage:
        return (
            type(provider.binding) is CoreHistoryBinding
            and HistoryBoundStorage.phase_session is _HISTORY_PHASE_READER
            and initial_preparation_provider_original(provider.native)
        )
    return initial_preparation_provider_original(provider)


def has_native_scoped_reader(provider):
    from branespace.app.runtime.storage.selection import initial_preparation_provider_original

    if type(provider) is HistoryBoundStorage:
        return (
            type(provider.binding) is CoreHistoryBinding
            and HistoryBoundStorage.scoped_admission_facts is _SCOPED_HISTORY_READERS[0]
            and HistoryBoundStorage.model_disclosure_facts is _SCOPED_HISTORY_READERS[1]
            and HistoryBoundStorage.model_run_admission_facts is _SCOPED_HISTORY_READERS[2]
            and initial_preparation_provider_original(provider.native)
        )
    return initial_preparation_provider_original(provider)
