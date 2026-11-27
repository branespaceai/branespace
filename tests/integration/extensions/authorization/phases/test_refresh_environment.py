"""Detached refresh parent values retain every live canonical and runtime join."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.review import (
    prepare_refresh_environment,
    require_saved_ceremony_inputs,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    inspect_oauth_discovery_source,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.tools.remote.sources import CustomRemoteSourceContent
from branespace.kernel.services.capabilities.registry import ActivePluginDescriptor
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.effects import (
    OAUTH_TOKEN_REFRESH,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
)
from tests.integration.extensions.authorization.lifecycle import test_refresh as refresh_fixture


class RefreshEnvironmentTests(OAuthDiscoveryScenario, unittest.TestCase):
    initial = refresh_fixture.OAuthRefreshTests.initial

    def test_warm_refresh_query_reconstructs_every_retained_selector(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.initial()
        with self._refresh_provider.session(readonly=True) as session:
            reader = session.oauth_refresh_reader()
            options = dict(
                connection_id=self.connection.connection_id,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            )
            _, first = reader.acquire(session, **options)
            roots = reader._roots
            reader._roots = replace(
                roots, source_reference=dict(roots.source_reference, source_id=str(uuid4()))
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                reader.acquire(session, **options)
            reader._roots = roots
            _, current = reader.acquire(session, **options)
            self.assertEqual(current.source_reference, first.source_reference)
            self.assertEqual(current.inputs.selection, first.inputs.selection)

    def test_final_refresh_query_rechecks_prospective_custody_against_current_lease(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.initial()
        with self._refresh_provider.session(readonly=True) as session:
            reader = session.oauth_refresh_reader()
            options = dict(
                connection_id=self.connection.connection_id,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                planned_operation_id=str(uuid4()),
                planned_effect_id=str(uuid4()),
            )
            reader.acquire(session, **options)
            # The changed subject is absent too. Absence alone must not prove
            # custody for a different lease generation's deterministic identity.
            reader._planned = (*reader._planned[:2], str(uuid4()))
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                reader.acquire(session, **options)

    def test_cold_refresh_returns_final_query_facts_after_seed_interleaving(self):
        from branespace.data_layer.common.authorization_journal.phase.acquisition import (
            RefreshPhaseReader,
        )

        previous, vault = self.initial()
        original, changed = RefreshPhaseReader._seed, []

        def interleaved(reader, connection, options):
            result = original(reader, connection, options)
            if not changed:
                changed.append(None)
                with self.network(
                    (
                        dict(
                            access_token="disposable.interleaved.refresh",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ):
                    changed[0] = refresh_fixture.OAuthRefreshTests.refresh(self, previous, vault)
            return result

        # No enclosing transaction: the committed refresh occurs between the
        # seed and full query, as it can under the private statement read profile.
        with (
            self._refresh_provider.session(readonly=True) as session,
            patch.object(RefreshPhaseReader, "_seed", interleaved),
        ):
            reader = session.oauth_refresh_reader()
            _, facts = reader.acquire(
                session,
                connection_id=self.connection.connection_id,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            )
        self.assertEqual(len(changed), 1)
        self.assertNotEqual(previous.pointer, changed[0].pointer)
        self.assertEqual(facts.ceremony.state.publications[3], changed[0].pointer)
        self.assertEqual(facts.ceremony.state.lease, changed[0].lease)

    def test_confirmation_keeps_exact_coordinates_without_retaining_the_live_reader(self):
        from branespace.data_layer.common.authorization_journal.phase.acquisition import (
            RefreshPhaseReader,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            ReadRefreshCurrent,
        )

        self.initial()
        provider = self._refresh_provider
        readers = []
        acquire = RefreshPhaseReader.acquire

        def capture(reader, *args, **kwargs):
            readers.append(reader)
            return acquire(reader, *args, **kwargs)

        self.enterContext(patch.object(RefreshPhaseReader, "acquire", capture))
        committed = provider.oauth_refresh_confirmation_reader()
        self.addCleanup(committed.close)
        with provider.oauth_refresh_session(readonly=True) as owner:
            result = owner.read_oauth_refresh_current(
                ReadRefreshCurrent(self.connection.connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
            )
            reader, facts = readers[-1], result.facts
            confirmation = facts.confirmation
            self.assertFalse(hasattr(confirmation, "reader"))
            # Altering the original reader's later selection cannot alter a
            # previously issued confirmation's immutable query coordinates.
            reader._roots, reader._pins, reader._coordinate = None, (), None
        current = committed.observe_phase(
            confirmation, cursor=facts.frontier.storage_observation.cursor
        )
        self.assertTrue(facts.frontier.same_dependencies(current))
        with provider.oauth_refresh_session(readonly=True) as owner:
            replacement = owner.read_oauth_refresh_current(
                ReadRefreshCurrent(self.connection.connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
            )
            copied = replace(
                replacement.facts.confirmation,
                reader=readers[-1],
                options=dict(replacement.facts.confirmation.options),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            committed.observe_phase(copied)
        with provider.phase_session(readonly=True) as generic:
            generic.read_oauth_refresh_current(
                ReadRefreshCurrent(self.connection.connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
            )
            with self.assertRaises(TransactionScopeError):
                generic.restrict_to_oauth_refresh()

    def test_detached_environment_rechecks_all_current_parents_without_storage_or_callbacks(self):
        previous, _ = self.initial()
        mounted = self.commands._mounted
        runtime = mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots)
        provider = self._refresh_provider
        committed = provider.preparation_reader()
        self.addCleanup(committed.close)
        captured = []
        with _borrow_observed_runtime_sources(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted,
            runtime=runtime,
        ) as borrowed:

            def acquire(storage, scope):
                observation, facts = storage.oauth_refresh_reader().acquire(
                    storage,
                    connection_id=self.connection.connection_id,
                    profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                    plugin_ids=borrowed.plugin_ids,
                    runtime_cursor=borrowed.cursor,
                )
                captured.append(facts)
                return observation, facts

            def confirm(cursor):
                facts = captured[-1]
                observed = committed.observe_phase(facts.confirmation, cursor=cursor)
                self.assertTrue(facts.frontier.same_dependencies(observed))
                borrowed.require_current()
                return observed.storage_observation

            with (
                provider.phase_session(readonly=True) as owner,
                owner.observation_phase(acquire, confirm) as (_, _, facts),
            ):
                pass
            approval = next(
                a
                for a in previous.approvals
                if a.digest == previous.binding["ceremony_approval_digest"]
            )
            operation = next(
                o
                for o in previous.operations
                if o.record.payload["operation_id"] == approval.payload["operation_id"]
            )
            exchange = next(
                e
                for e in previous.effects
                if e.record.payload["operation_id"] == approval.payload["operation_id"]
                and e.pending is not None
                and e.record.kind == "code_exchange"
            )
            arguments = dict(
                storage_session=None,
                home=self.home,
                plugin_source_roots=self.roots,
                runtime=runtime,
                source_id=facts.source_reference["source_id"],
                revision=facts.source_reference["source_revision"],
                consumer_class=facts.source_reference["consumer_class"],
                callback_uri=facts.inputs.registration.payload["callback_uri"],
                connection_id=self.connection.connection_id,
                _source_inputs=borrowed.source_inputs,
                _current_inputs=facts.inputs,
                _activation_facts=facts.activations,
                _observed_history=facts.frontier.storage_observation.history,
            )
            with patch(
                "sqlite3.connect", side_effect=AssertionError("detached join opened storage")
            ):
                inputs = inspect_oauth_discovery_source(**arguments)
                require_saved_ceremony_inputs(
                    inputs=inputs,
                    operation=operation.record,
                    approval=approval,
                    pending=exchange.pending,
                )
                environment = prepare_refresh_environment(
                    inputs=inputs,
                    approval=approval,
                    activation_facts=facts.activations,
                    runtime_cursor=borrowed.cursor,
                    runtime_history=borrowed.history,
                    publication_plugin_ids=borrowed.plugin_ids,
                    refresh_provider=next(
                        p
                        for p in runtime.active_capabilities.descriptors_for(
                            OAUTH_TOKEN_REFRESH.capability_name
                        )
                        if p.provider_id == OAUTH_TOKEN_REFRESH.provider_id
                    ),
                    refresh_caller=ActivePluginDescriptor(
                        OAUTH_STEWARD_PLUGIN_ID,
                        runtime.active_capabilities.required_by_plugin(OAUTH_STEWARD_PLUGIN_ID),
                    ),
                )
                current = dict(
                    source=facts.inputs.source,
                    connection=facts.inputs.connection,
                    connection_revision=facts.inputs.connection_revision,
                    registration=facts.inputs.registration,
                    selection=facts.inputs.selection,
                    activations=facts.activations,
                )
                environment.require_current_inputs(**current)
                environment.require_parents(
                    operation=operation.record, approval=approval, pending=exchange.pending
                )
                environment.require_policy()
                for missing in (
                    "_source_inputs",
                    "_current_inputs",
                    "_activation_facts",
                    "_observed_history",
                ):
                    with self.subTest(missing=missing), self.assertRaises(ValueError):
                        inspect_oauth_discovery_source(**(arguments | {missing: None}))

                source = current["source"]
                changed_content = CustomRemoteSourceContent(
                    dict(source.content.payload, public_name="Changed")
                )
                variants = (
                    {"source": replace(source, revision=source.revision + 1)},
                    {"source": replace(source, state="disabled")},
                    {"source": replace(source, content=changed_content)},
                    {
                        "source": replace(
                            source,
                            connection_created_event_id="00000000-0000-4000-8000-000000009999",
                        )
                    },
                    {"source": None},
                    {"connection_revision": current["connection_revision"] + 1},
                    {
                        "connection": replace(
                            current["connection"],
                            settings=dict(current["connection"].settings, changed=True),
                        )
                    },
                    {
                        "activations": tuple(
                            replace(
                                f,
                                lifecycle=replace(f.lifecycle, state=PluginLifecycleState.DISABLED),
                            )
                            if f.lifecycle.plugin_id == OAUTH_STEWARD_PLUGIN_ID
                            else f
                            for f in current["activations"]
                        )
                    },
                )
                for variant in variants:
                    with self.subTest(changed=tuple(variant)), self.assertRaises(ValueError):
                        environment.require_current_inputs(**(current | variant))

                class Hostile:
                    @property
                    def payload(self):
                        raise AssertionError("untrusted property executed")

                with self.assertRaises(ValueError):
                    replace(environment, metadata_adapter=Hostile())
                with self.assertRaises(ValueError):
                    environment.require_current_inputs(**(current | {"connection": Hostile()}))
