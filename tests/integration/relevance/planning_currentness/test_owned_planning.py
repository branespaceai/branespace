"""Fixed planning inputs share the real worker's existing selected read phase."""

import unittest
from contextlib import contextmanager
from dataclasses import asdict, replace
from types import MethodType
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.persistence.projections import ProjectionStorageSession
from branespace.data_layer.common.relevance.current.phase import CurrentOperationObservation
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationObservation
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.runtime import test_selected_worker as fixture


class OwnedPlanningContract:
    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def start(self, *, messages=1):
        self.case.prepare(text_only_source=True)
        for index in range(messages - 1):
            self.case.message(self.case.focus, text=f"Synthetic bounded planning item {index}")
        authorization = self.case.authorize()
        service = self.case.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        return service, authorization

    @contextmanager
    def observed_fixed(self, *, compare=False):
        original, observations = CurrentOperationObservation.planning_facts, []

        def read(owner, request):
            fixed = original(owner, request)
            observations.append((owner, request, fixed))
            if compare and fixed is not NotImplemented:
                session = owner._session
                self.assertIs(owner._phase, session.transactions._storage_phase)
                self.assertIs(owner._scope, owner._phase.scope)
                self.assertEqual(
                    fixed.activations,
                    session.lifecycle.current_activation_facts(
                        plugin_ids=request.activation_plugin_ids,
                    ),
                )
                self.assertEqual(
                    fixed.authority.settings,
                    tuple(
                        (identity, session.settings.get(plugin_id=identity))
                        for identity in request.authority.settings_plugin_ids
                    ),
                )
                for value in fixed.authority.scoped_grants:
                    self.assertEqual(
                        (value.record, value.event_revision),
                        session.scoped_permissions.get_current_with_event_revision(
                            **asdict(value.selector)
                        ),
                    )
                payload = request.record.authorization.payload
                self.assertEqual(
                    fixed.promoted,
                    session.relevance_projections.get_promoted_for_source(
                        **{
                            key: payload[key]
                            for key in (
                                "source_plugin_id",
                                "source_authority_id",
                                "source_corpus_id",
                                "provider_id",
                                "provider_plugin_id",
                            )
                        },
                    ),
                )
            return fixed

        with patch.object(CurrentOperationObservation, "planning_facts", read):
            yield observations

    def test_full_batch_uses_equivalent_fixed_facts_and_keeps_material_owner(self):
        service, authorization = self.start(messages=64)
        capture, batches = worker_protocol.capture_vector_sources, []

        def capture_sources(**values):
            result = capture(**values)
            if values["items"]:
                storage = values["storage"]
                self.assertIsNotNone(storage.current_operation)
                self.assertEqual(len(storage.current_operation.read().material), 64)
                self.assertEqual(storage._planning_fixed is not None, self.optimized)
                batches.append(len(values["items"]))
            return result

        with (
            self.observed_fixed(compare=True) as observed,
            patch.object(
                worker_protocol,
                "capture_vector_sources",
                capture_sources,
            ),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertEqual(batches, [64])
        # Worker entry, claim/model entry and receipt release. An unsupported
        # writer may retire untouched before the complete ordinary preparation.
        unused = sum(
            owner._scope is not None and facts is NotImplemented for owner, _, facts in observed
        )
        self.assertEqual(len(observed), 3 + unused)
        self.assertTrue(
            all((fixed is not NotImplemented) == self.optimized for _, _, fixed in observed)
        )
        for owner, request, _ in observed:
            with self.assertRaises(TransactionScopeError):
                owner.planning_facts(request)
        self.case.finish(service, authorization)
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            promoted = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertEqual(session.message_vectors.count(job_id=promoted.job_id), 64)

    @contextmanager
    def observed_preoperation(self, *, compare=False):
        from branespace.data_layer.common.relevance.planning import read as planning_read

        acquire, fixed_read = (
            ProjectionStorageSession.acquire_planning_fixed,
            planning_read._acquire_fixed,
        )
        observations, fixed_calls = [], []

        def fixed(session, request, **options):
            fixed_calls.append((session, request))
            return fixed_read(session, request, **options)

        def observe(owner, request):
            before = len(fixed_calls)
            result = acquire(owner, request)
            if request.operation is None:
                session = owner.source.session
                phase = session.transactions._storage_phase
                self.assertIsNone(owner.current_operation)
                self.assertIs(phase.session, session)
                self.assertIsNone(phase.scope)
                self.assertEqual(phase.observation.history, request.history)
                self.assertEqual(len(fixed_calls) - before, int(result is not NotImplemented))
                observations.append((owner, request, result, phase))
                if compare and result is not NotImplemented:
                    self.assertEqual(
                        result.activations,
                        session.lifecycle.current_activation_facts(
                            plugin_ids=request.activation_plugin_ids,
                        ),
                    )
                    self.assertEqual(
                        result.authority.settings,
                        tuple(
                            (key, session.settings.get(plugin_id=key))
                            for key in request.authority.settings_plugin_ids
                        ),
                    )
                    for value in result.authority.scoped_grants:
                        self.assertEqual(
                            (value.record, value.event_revision),
                            session.scoped_permissions.get_current_with_event_revision(
                                **asdict(value.selector)
                            ),
                        )
                    self.assertIs(phase, session.transactions._storage_phase)
            return result

        with (
            patch.object(planning_read, "_acquire_fixed", fixed),
            patch.object(
                ProjectionStorageSession,
                "acquire_planning_fixed",
                observe,
            ),
        ):
            yield observations

    def test_preoperation_fixed_facts_share_existing_read_and_retire(self):
        service, authorization = self.start()
        with self.observed_preoperation(compare=True) as observed:
            attempt = service.run_once()
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.case.finish(service, authorization)
        self.assertTrue(observed)  # The original scalar path never enters this optional owner.
        for owner, request, facts, phase in observed:
            self.assertEqual(facts is not NotImplemented, self.optimized)
            self.assertTrue(phase._closed)
            self.assertIsNone(owner._planning_fixed)
            if self.optimized:
                with self.assertRaises(TransactionScopeError):
                    owner.source.session.projection_planning_fixed_facts(request)

    def test_owned_connection_facts_are_fresh_and_decline_replaced_connection_reader(self):
        from branespace.kernel.domain.substrate.connections import new_connection_id

        service, _ = self.start()
        with self.observed_preoperation() as observed:
            self.assertEqual(str(service.run_once().state), "applied")
        request = replace(observed[0][1], connection_type_id="ai.test.embedding.connection")
        connections = []
        for index in range(2):
            with self.case.storage.session() as session, session.transaction():
                connection = session.connections.create(
                    connection_id=new_connection_id(),
                    display_name=f"Synthetic embedding {index}",
                    connection_type_id=request.connection_type_id,
                    declaring_plugin_id="ai.test.embedding",
                    connection_type_digest="sha256:" + "a" * 64,
                    settings={"endpoint": "http://127.0.0.1:11434"},
                    secret_refs={},
                )
                default = session.connections.set_global_default(
                    connection_type_id=request.connection_type_id,
                    connection_id=connection.connection_id,
                )
            with service._storage.read() as storage:
                fixed = storage.acquire_planning_fixed(request)
                if self.optimized:
                    self.assertEqual(fixed.connection, connection)
                    self.assertEqual(fixed.connection_default, default)
                    connections.append(fixed.connection.connection_id)
                else:
                    self.assertIs(fixed, NotImplemented)
        if self.optimized:
            self.assertEqual(len(set(connections)), 2)
            with service._storage.read() as storage:
                connection_type = type(storage.source.session.connections)
                with patch.object(
                    connection_type, "get", side_effect=AssertionError("Replaced reader entered")
                ):
                    self.assertIs(storage.acquire_planning_fixed(request), NotImplemented)

    def test_history_only_planning_preserves_admission_pins_and_lifetime(self):
        from branespace.data_layer.common.relevance.planning import read as planning_read

        service, authorization = self.start()
        with self.observed_preoperation() as observed:
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertTrue(observed)
        request = observed[0][1]
        # A different admission profile must not borrow the revision-pinned pool.
        provider = replace(self.case.storage, expected_revision=None, connection_owner=None)
        with (
            provider.phase_session(readonly=True, expected_history=request.history) as owner,
            owner.admitted_read() as (session, history),
        ):
            self.assertEqual(history, request.history)
            self.assertIsNone(session._expected_revision)
            self.assertIsNone(session.transactions._storage_phase.observation.revision)
            read = getattr(
                session, "projection_planning_fixed_facts", lambda request: NotImplemented
            )
            facts = read(request)
            self.assertEqual(facts is not NotImplemented, self.optimized)
            if self.optimized:
                self.assertEqual(facts.request, request)
                self.assertEqual(facts.authority.identity, session.local_identity.read())
                foreign = replace(
                    history, identity=replace(history.identity, store_id=str(uuid4()))
                )
                foreign_cursors = tuple(
                    replace(cursor, store_id=foreign.identity.store_id)
                    for cursor in request.authority.runtime_cursors
                )
                foreign_request = replace(
                    request,
                    history=foreign,
                    authority=replace(
                        request.authority,
                        history=foreign,
                        runtime_cursors=foreign_cursors,
                    ),
                )
                revision = CoreStorageRevision(history.identity, 2, "a" * 64, "b" * 64)
                with patch.object(
                    planning_read,
                    "_acquire_fixed",
                    side_effect=AssertionError("Invalid pins reached planning SQL"),
                ):
                    with self.assertRaises(TransactionScopeError):
                        read(foreign_request)
                    with (
                        patch.object(session, "_expected_revision", revision),
                        self.assertRaises(TransactionScopeError),
                    ):
                        read(request)
        if self.optimized:
            with self.assertRaises(TransactionScopeError):
                read(request)
        self.case.finish(service, authorization)

    def assert_settings_revisions_advance(self, session, *revisions):
        self.assertEqual(len(set(revisions)), len(revisions))
        events = tuple(session.events.get_event(revision) for revision in revisions)
        self.assertTrue(all(event is not None for event in events))
        self.assertEqual(tuple(event.id for event in events), revisions)
        for event in events:
            self.assertEqual(event.event_type, "kernel.plugin_settings.replaced")
            self.assertEqual(event.payload["plugin_id"], fixture.VECTOR)
        for previous, current in zip(events, events[1:], strict=False):
            self.assertEqual(current.payload["previous_revision"], previous.id)
            self.assertGreater(current.sequence, previous.sequence)

    def test_preoperation_revocation_is_fresh_before_count_or_worker(self):
        service, authorization = self.start()
        planner, changed, errors, counts = service._planner, [], [], []
        prepare, count = planner.prepare_for_record, self.case.resolver._source_item_upper_bound

        def guarded_count(**values):
            if changed:
                counts.append(True)
                raise AssertionError("Revoked pre-operation inputs reached private source counting")
            return count(**values)

        def change(record, **options):
            self.assertFalse(changed)
            child = authorization.embedding_preplan.document_embedding_child
            selector = ScopedPermissionGrant(
                child.binding.caller_plugin_id,
                MODEL_EMBED_CAPABILITY_NAME,
                MODEL_EMBED_REQUIRED_RISK_CLASS,
                child.authority_scope.schema_id,
                child.authority_scope.digest,
            )
            with self.case.storage.session() as session, session.transaction() as scope:
                result = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke_in_current_transaction(scope=scope, **asdict(selector), actor_id=None)
                self.assertTrue(result.grant_found)
                self.assertFalse(result.already_revoked)
            with self.case.storage.session(readonly=True) as session, session.read_snapshot():
                current, _ = session.scoped_permissions.get_current_with_event_revision(
                    **asdict(selector)
                )
                self.assertEqual(current.status.value, "revoked")
            changed.append(
                True
            )  # Acknowledged mutation and canonical readback precede preparation.
            try:
                return prepare(record, **options)
            except Exception as error:
                errors.append(error)
                raise

        with (
            self.observed_preoperation() as observed,
            patch.object(
                planner,
                "prepare_for_record",
                change,
            ),
            patch.object(self.case.resolver, "_source_item_upper_bound", guarded_count),
        ):
            attempt = service.run_once()
        self.assertEqual(changed, [True])
        self.assertEqual(counts, [])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RelevanceEmbeddingPermissionNeeded)
        self.assertTrue(observed)
        self.assertTrue(
            all((facts is not NotImplemented) == self.optimized for _, _, facts, _ in observed)
        )
        self.assertNotEqual(str(attempt.state), "applied")
        self.assertFalse(self.case.call_log.exists())

    def test_preoperation_equal_publication_reconstructs_from_current_facts(self):
        from branespace.app.services.relevance.runtime import embedding_plans as bindings_module

        service, authorization = self.start()
        planner = service._planner
        prepare, count = planner.prepare_for_record, self.case.resolver._source_item_upper_bound
        select = bindings_module.ProjectionEmbeddingPlanBindings.resolve_selection
        resolve = bindings_module.resolve_projection_embedding_binding
        changed, revisions, selections, metadata, counts = [], [], [], [], []

        def change(record, **options):
            self.assertEqual(changed, [])
            seed = self.case.resolver._embedding_bindings._active_attempt().seed
            self.assertIsNotNone(seed)
            self.assertEqual(seed.selection[1].facts.settings_revision, self.case.settings.revision)
            previous = self.case.settings
            revisions.append(previous.revision)
            for _ in range(2):
                previous = replace_plugin_settings(
                    home=self.case.home,
                    plugin_source_roots=(self.case.catalog,),
                    plugin_id=fixture.VECTOR,
                    settings=self.case.settings.settings,
                    expected_revision=previous.revision,
                    command_origin="local.cli",
                    storage_provider=self.case.storage,
                )
                revisions.append(previous.revision)
            with self.case.storage.session(readonly=True) as session, session.read_snapshot():
                current = session.settings.get(plugin_id=fixture.VECTOR)
                self.assertEqual(current.settings, self.case.settings.settings)
                self.assertEqual(current.revision, revisions[-1])
                self.assert_settings_revisions_advance(session, *revisions)
            changed.append(True)
            return prepare(record, **options)

        def fresh_selection(owner, **options):
            self.assertEqual(changed, [True])
            self.assertEqual(options["facts"].settings_revision, revisions[-1])
            result = select(owner, **options)
            selections.append(result is None)
            return result

        def fresh_metadata(**options):
            self.assertTrue(selections)
            self.assertTrue(selections[0])  # The stale seed did not become a current selection.
            self.assertTrue(all(phase._closed for _, _, _, phase in observed))
            metadata.append(True)
            return resolve(**options)

        def current_count(**options):
            self.assertEqual(changed, [True])
            self.assertTrue(metadata)  # Fresh metadata reconstruction preceded source cardinality.
            if self.optimized:
                self.assertTrue(observed)
                fixed = observed[0][2]
                self.assertIsNot(fixed, NotImplemented)
                self.assertEqual(
                    dict(fixed.authority.settings)[fixture.VECTOR].revision, revisions[-1]
                )
                self.assertEqual(
                    tuple(value.record.status.value for value in fixed.authority.scoped_grants),
                    ("active", "active"),
                )
            counts.append(True)
            return count(**options)

        with (
            self.observed_preoperation() as observed,
            patch.object(
                planner,
                "prepare_for_record",
                change,
            ),
            patch.object(
                bindings_module.ProjectionEmbeddingPlanBindings,
                "resolve_selection",
                fresh_selection,
            ),
            patch.object(bindings_module, "resolve_projection_embedding_binding", fresh_metadata),
            patch.object(self.case.resolver, "_source_item_upper_bound", current_count),
        ):
            attempt = service.run_once()
        self.assertEqual(changed, [True])
        self.assertTrue(counts)
        self.assertTrue(metadata)
        self.assertTrue(selections[0])
        self.assertTrue(observed)
        self.assertTrue(
            all((facts is not NotImplemented) == self.optimized for _, _, facts, _ in observed)
        )
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.case.finish(service, authorization)

    def test_preoperation_self_restoring_settings_reader_declines_before_fixed_query(self):
        service, authorization = self.start()
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            settings_type = type(session.settings)
        original, calls = settings_type.get, []

        def restored(owner):
            settings_type.get = original
            calls.append(True)
            return MethodType(original, owner)

        with (
            patch.object(settings_type, "get", property(restored)),
            self.observed_preoperation() as observed,
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertEqual(calls, [True])
        self.assertTrue(observed)
        self.assertIs(observed[0][2], NotImplemented)
        self.case.finish(service, authorization)

    def test_preoperation_inherited_optional_session_default_keeps_ordinary_worker(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession

        class OrdinarySession(ConversationStorageSession):
            pass

        self.assertNotIn("projection_planning_fixed_facts", vars(OrdinarySession))
        service, authorization = self.start()
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            session_type = type(session)
        with (
            patch.object(
                session_type,
                "projection_planning_fixed_facts",
                OrdinarySession.projection_planning_fixed_facts,
                create=True,
            ),
            self.observed_preoperation() as observed,
        ):
            attempt = service.run_once()
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.case.finish(service, authorization)
        self.assertTrue(observed)
        self.assertTrue(all(value is NotImplemented for _, _, value, _ in observed))

    def changed_before_worker(self, *, settings=False):
        service, _ = self.start()
        invoker, changed, errors, counts = service._worker_invoker, [], [], []
        invoke, count = invoker.invoke, self.case.resolver._source_item_upper_bound

        def guarded_count(**values):
            if changed:
                counts.append(True)
                raise AssertionError("Changed planning inputs reached private source counting")
            return count(**values)

        def change(**values):
            prepared = values["prepared"]
            if settings:
                replace_plugin_settings(
                    home=self.case.home,
                    plugin_source_roots=(self.case.catalog,),
                    plugin_id=fixture.VECTOR,
                    settings=self.case.settings.settings,
                    expected_revision=self.case.settings.revision,
                    command_origin="local.cli",
                    storage_provider=self.case.storage,
                )
                with self.case.storage.session(readonly=True) as session, session.read_snapshot():
                    current = session.settings.get(plugin_id=fixture.VECTOR)
                    self.assert_settings_revisions_advance(
                        session, self.case.settings.revision, current.revision
                    )
            else:
                child = prepared.provider_plan.document_embedding_child
                selector = ScopedPermissionGrant(
                    child.binding.caller_plugin_id,
                    MODEL_EMBED_CAPABILITY_NAME,
                    MODEL_EMBED_REQUIRED_RISK_CLASS,
                    child.authority_scope.schema_id,
                    child.authority_scope.digest,
                )
                with self.case.storage.session() as session, session.transaction() as scope:
                    result = ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(scope=scope, **asdict(selector), actor_id=None)
                    self.assertTrue(result.grant_found)
                    self.assertFalse(result.already_revoked)
                with self.case.storage.session(readonly=True) as session, session.read_snapshot():
                    record, _ = session.scoped_permissions.get_current_with_event_revision(
                        **asdict(selector)
                    )
                    self.assertEqual(record.status.value, "revoked")
            changed.append(True)  # Only after acknowledged mutation and canonical verification.
            try:
                return invoke(**values)
            except Exception as error:
                errors.append(error)
                raise

        with (
            self.observed_fixed() as observed,
            patch.object(invoker, "invoke", change),
            patch.object(
                self.case.resolver,
                "_source_item_upper_bound",
                guarded_count,
            ),
        ):
            attempt = service.run_once()
        self.assertEqual(changed, [True])
        self.assertEqual(counts, [])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(
            errors[0],
            RelevanceHostProjectionMaintenanceUnavailable
            if settings
            else RelevanceEmbeddingPermissionNeeded,
        )
        self.assertTrue(
            observed
        )  # Refusal reached the intended new owner, not an earlier fixture error.
        self.assertTrue(
            all((fixed is not NotImplemented) == self.optimized for _, _, fixed in observed)
        )
        self.assertNotEqual(str(attempt.state), "applied")
        self.assertFalse(self.case.call_log.exists())

    def test_settings_change_refuses_before_count_and_worker(self):
        self.changed_before_worker(settings=True)

    def test_model_revocation_refuses_before_count_and_worker(self):
        self.changed_before_worker()

    def test_replaced_settings_descriptor_keeps_ordinary_reader(self):
        service, authorization = self.start()
        invoker, invoke, calls, observed = (
            service._worker_invoker,
            service._worker_invoker.invoke,
            [],
            [],
        )
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            settings_type = type(session.settings)
        original = settings_type.get

        def restored(owner):
            settings_type.get = original
            calls.append(True)
            return MethodType(original, owner)

        def custom(**values):
            with (
                patch.object(settings_type, "get", property(restored)),
                self.observed_fixed() as results,
            ):
                result = invoke(**values)
                observed.extend(results)
                return result

        with patch.object(invoker, "invoke", custom):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertEqual(calls, [True])
        self.assertTrue(observed)
        self.assertIs(observed[0][2], NotImplemented)
        self.case.finish(service, authorization)

    def test_replaced_plan_callable_keeps_original_keyword_shape(self):
        service, authorization = self.start()
        planner, calls = service._planner, []
        original = planner._revalidate_provider_plan

        def custom(**values):
            self.assertNotIn("planning_request", values)
            calls.append(True)
            return original(**values)

        with (
            patch.object(planner, "_revalidate_provider_plan", custom),
            self.observed_fixed() as observed,
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertTrue(calls)
        self.assertEqual(observed, [])
        self.case.finish(service, authorization)

    def test_protocol_omission_keeps_ordinary_worker_and_confirmed_completion(self):
        service, authorization = self.start()

        class OrdinaryObservation(ProjectionOperationObservation):
            def __init__(self, current):
                self.request, self.current = current.request, current

            def read(self):
                return self.current.read()

            def refresh(self):
                return self.current.refresh()

            def unchanged(self):
                return self.current.unchanged()

        self.assertNotIn("planning_facts", vars(OrdinaryObservation))
        provider_type = type(self.case.storage)
        original_phase = provider_type.projection_operation_session
        original_acquire = ProjectionStorageSession.acquire_planning_fixed
        observations, declines = [], []

        @contextmanager
        def ordinary_phase(provider, request, **options):
            with original_phase(provider, request, **options) as (session, scope, current):
                if options.get("readonly"):
                    current = OrdinaryObservation(current)
                    observations.append(current)
                yield session, scope, current

        def acquire(owner, request):
            if owner.current_operation is None:
                return original_acquire(owner, request)
            self.assertIs(type(owner.current_operation), OrdinaryObservation)
            result = original_acquire(owner, request)
            self.assertIs(result, NotImplemented)
            self.assertIsNone(owner._planning_fixed)
            declines.append(True)
            return result

        with (
            patch.object(provider_type, "projection_operation_session", ordinary_phase),
            patch.object(ProjectionStorageSession, "acquire_planning_fixed", acquire),
            self.observed_fixed() as optimized,
        ):
            attempt = service.run_once()
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.case.finish(service, authorization)
        self.assertTrue(declines)  # The inherited optional default was actually consumed.
        self.assertEqual(optimized, [])
        self.assertTrue(observations)
        for current in observations:
            self.assertTrue(current.unchanged())
            with self.assertRaises(TransactionScopeError):
                current.read()

    def test_oversized_inert_catalog_keeps_original_planner_and_ordinary_worker(self):
        from branespace.app.runtime.plugins import sources
        from branespace.app.services.relevance.maintenance.planning import (
            RelevanceHostProjectionPlanner,
        )
        from branespace.app.services.relevance.runtime.production import (
            _ORIGINAL_PLAN_REVALIDATOR,
            _ProductionRelevanceResolver,
        )
        from branespace.app.services.relevance.sources import catalog
        from branespace.kernel.domain.extensions.relevance_declarations import (
            MAX_ACTIVATED_RELEVANCE_SOURCES,
        )

        service, authorization = self.start()
        planner = service._planner
        self.assertIs(type(planner), RelevanceHostProjectionPlanner)
        self.assertIs(planner._revalidate_provider_plan.__func__, _ORIGINAL_PLAN_REVALIDATOR)
        self.assertIs(
            type(planner._revalidate_provider_plan.__self__), _ProductionRelevanceResolver
        )
        discover = sources.discover_activation_manifest_candidates
        original = discover(sources.discover_source_plugins(planner._plugin_source_roots))
        template = next(
            value
            for value in original
            if value.manifest is not None
            and (value.manifest.semantic_facets or value.manifest.domain_record_types)
        )
        inert = tuple(
            replace(template, plugin_id=identity, manifest=replace(template.manifest, id=identity))
            for identity in (
                f"fixture.inert.declaration_{index}"
                for index in range(MAX_ACTIVATED_RELEVANCE_SOURCES + 4)
            )
        )
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.lifecycle.current_activation_facts(
                    plugin_ids=tuple(value.plugin_id for value in inert),
                ),
                (),
            )
        discovered = []

        def candidates(discovery):
            values = (*discover(discovery), *inert)
            count = len(
                {
                    value.plugin_id
                    for value in values
                    if value.manifest is not None
                    and (value.manifest.semantic_facets or value.manifest.domain_record_types)
                }
            )
            self.assertGreater(count, MAX_ACTIVATED_RELEVANCE_SOURCES + 3)
            discovered.append(count)
            return values

        with (
            patch.object(sources, "discover_activation_manifest_candidates", candidates),
            patch.object(catalog, "discover_activation_manifest_candidates", candidates),
            self.observed_fixed() as optimized,
        ):
            attempt = service.run_once()
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.case.finish(service, authorization)
        self.assertTrue(discovered)
        self.assertEqual(optimized, [])
        self.assertIs(planner._revalidate_provider_plan.__func__, _ORIGINAL_PLAN_REVALIDATOR)


class SQLiteOwnedPlanningTests(OwnedPlanningContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedWorkerTests
    optimized = True


class PostgreSQLOwnedPlanningTests(OwnedPlanningContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedWorkerTests
    optimized = True


@unittest.skipUnless(fixture.ORACLE_AVAILABLE, fixture.ORACLE_REQUIRED)
class OracleOwnedPlanningTests(OwnedPlanningContract, unittest.TestCase):
    fixture_type = fixture.OracleSelectedWorkerTests
    optimized = True


@unittest.skipUnless(fixture.MYSQL_AVAILABLE, fixture.MYSQL_REQUIRED)
class MySQLOwnedPlanningTests(OwnedPlanningContract, unittest.TestCase):
    fixture_type = fixture.MySQLSelectedWorkerTests
    optimized = False


@unittest.skipUnless(fixture.SQLSERVER_AVAILABLE, fixture.SQLSERVER_REQUIRED)
class SQLServerOwnedPlanningTests(OwnedPlanningContract, unittest.TestCase):
    fixture_type = fixture.SQLServerSelectedWorkerTests
    optimized = False
