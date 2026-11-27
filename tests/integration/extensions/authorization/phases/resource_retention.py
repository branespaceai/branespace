"""One selected native resource closure: warm, committed change and corruption."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections import set_global_default_connection
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.data_layer.common.authorization_journal.ceremony.acquisition import reuse
from branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse import (
    CeremonyClosure,
)
from branespace.data_layer.common.authorization_journal.phase.acquisition import RefreshPhaseReader
from branespace.data_layer.common.authorization_journal.resource import observation
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)

from .closed_resource_reads import request_for


def verify_resource_retention(case):
    """Exercise real canonical data and exact selected phases, without a resource effect."""

    class ConsumerAbort(Exception):
        pass

    case.consumer_class = "typed_capability"
    TypedSelectionFixture.arrange_typed_provider(case)
    with case.initial(expires_in=3600) as (authorization, _vault):
        provider = replace(case.reopen(), **case._refresh_pins)
        grant_args = dict(
            home=case.home,
            caller_plugin_id=case.data["id"],
            capability_name="document.read",
            risk_class="low",
            command_origin="local.cli",
            storage_provider=provider,
        )
        case.assertEqual(grant_permission(**grant_args).status, "active")
        set_global_default_connection(
            home=case.home,
            connection_type_id=case.connection.connection_type_id,
            connection_id=case.connection.connection_id,
            command_origin="local.cli",
            storage_provider=provider,
        )
        publication = case.runtime._publication_metadata
        arguments = dict(
            connection_type_id=case.connection.connection_type_id,
            invocation_id=str(uuid4()),
            caller_plugin_id=case.data["id"],
            capability_name="document.read",
            plugin_ids=tuple(item[0] for item in publication.activation_namespace),
            runtime_cursor=publication.cursor,
        )
        reader = None

        def acquire(*, abort=False, mutate_returned=False):
            nonlocal reader
            with provider.phase_session(
                readonly=True, expected_history=case._refresh_pins["expected_history"]
            ) as owner:
                facts = None

                def observe(storage, scope):
                    nonlocal reader, facts
                    case.assertIsNone(scope)
                    if reader is None:
                        reader = storage.oauth_resource_reader()
                    observation, facts = reader.acquire(storage, **arguments)
                    return observation, facts

                def confirm(cursor):
                    return reader.confirm(
                        provider,
                        facts,
                        plugin_ids=arguments["plugin_ids"],
                        cursor=cursor,
                    )

                with owner.observation_phase(observe, confirm) as (_, _, result):
                    result.require_issued()
                    case.assertEqual(result.storage_observation.history, publication.history)
                    if abort:
                        raise ConsumerAbort
                    if mutate_returned:
                        # Returned internal DTO containers cannot rewrite the
                        # private candidate later published by this phase.
                        result.ceremony.rows.clear()
            reader.accept_selectors(result)
            return result

        original = RefreshPhaseReader._read
        native = LeaseConnection._invoke_native
        guard_queries = []

        def execute(connection, call, *args, **kwargs):
            if (
                getattr(call, "__name__", None) in {"execute", "executemany"}
                and args
                and type(args[0]) is str
                and "ceremony_guard_keys" in args[0]
            ):
                guard_queries.append(args[0])
            return native(connection, call, *args, **kwargs)

        with (
            patch.object(
                RefreshPhaseReader, "_read", autospec=True, side_effect=original
            ) as payload,
            patch.object(LeaseConnection, "_invoke_native", autospec=True, side_effect=execute),
        ):
            try:
                with case.assertRaises(ConsumerAbort):
                    acquire(abort=True)
                case.assertIsNone(reader._retained)
                case.assertEqual(payload.call_count, 1)
                payload.reset_mock()
                first = acquire(mutate_returned=True)
                case.assertEqual(payload.call_count, 2)  # entry and independent exit
                case.assertEqual(len(first.permissions), 1)
                # Only inert canonical provenance survives. Permission results,
                # issued phase facts and their native observations do not.
                retaining = reader._retained is not None
                if (
                    reader._reader._components.dialect == "sqlite"
                    or reader._reader._components.mutation_revision is not None
                ):
                    case.assertTrue(
                        retaining, "The admitted protected clock must enable closure reuse."
                    )
                if retaining:
                    case.assertIs(type(reader._retained[1]), CeremonyClosure)
                payload.reset_mock()
                guard_queries.clear()
                warm = acquire()
                case.assertTrue(warm.ceremony.rows)
                case.assertEqual(warm.frontier, first.frontier)
                case.assertIsNot(warm.storage_observation, first.storage_observation)
                # Both entry and independent exit still acquire current
                # authority. A retained closure replaces only canonical SQL.
                case.assertEqual(payload.call_count, 2)
                case.assertEqual(
                    sum(call.kwargs.get("closure") is not None for call in payload.call_args_list),
                    2 if retaining else 0,
                )
                case.assertEqual(len(guard_queries), 2 if retaining else 0)
                case.assertTrue(all("permission_grants" in query for query in guard_queries))

                # A separate ordinary committed writer changes an actual raw
                # grant dependency; the cached ACTIVE fact must disappear.
                case.assertEqual(revoke_permission(**grant_args).status, "revoked")
                payload.reset_mock()
                revoked = acquire()
                case.assertEqual(revoked.permissions, ())
                case.assertEqual(payload.call_count, 2)
                payload.reset_mock()
                guard_queries.clear()
                case.assertEqual(acquire().permissions, ())
                case.assertEqual(payload.call_count, 2)
                case.assertEqual(len(guard_queries), 2 if retaining else 0)

                # Raw graph change without a canonical event still advances
                # the protected clock and must force canonical revalidation.
                with (
                    provider.session(readonly=False) as storage,
                    storage.transactions.transaction(),
                ):
                    access = reader._reader._components.access(storage._connection)
                    before = access.read("SELECT MAX(sequence) AS value FROM events", {}, 1)[0][
                        "value"
                    ]
                    case.assertEqual(
                        access.write(
                            "UPDATE branes SET brane_type="
                            + access.bind("kind")
                            + " WHERE id="
                            + access.bind("identity"),
                            {
                                "kind": "fixture.invalid.authorization",
                                "identity": authorization.authorization_id,
                            },
                        ),
                        1,
                    )
                    case.assertEqual(
                        access.read("SELECT MAX(sequence) AS value FROM events", {}, 1)[0]["value"],
                        before,
                    )
                payload.reset_mock()
                with case.assertRaises(AuthorizationCeremonyUnavailable):
                    acquire()
                case.assertEqual(payload.call_count, 1)
            finally:
                if reader is not None:
                    reader.close()


def verify_prompt_ceremony_reuse(case, *, foreign=False, substituted=False):
    """Repeated public reads omit canonical SQL but never stale graph authority."""
    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from tests.support.agents.performance.budgets import statement_executions
    from tests.support.agents.performance.timer import StageTimer

    def denied(*args, **kwargs):
        raise AssertionError("Read-only ceremony fixture invoked a writer callback")

    with case.ready_resource() as (authorization, _vault):
        publication = case.runtime._publication_metadata
        provider = publication.storage_provider
        with PreparationObservations(
            provider=provider, history=publication.history, require_local=lambda: None
        ) as observations:

            def acquire():
                timer = StageTimer(capture_statement_callsites=True)
                timer.watch(
                    LeaseConnection._invoke_native, kind="statement", label="native_statement"
                )
                with timer, observations.stage() as stage:
                    store = stage.session.authorization_ceremony_store(
                        require_parents_current=denied,
                        require_presenter_decision=denied,
                        require_coordinator_start=denied,
                    )
                    result = store.get_current(authorization.authorization_id)
                return result, timer.snapshot()

            initial, cold = acquire()
            current, warm = acquire()
            case.assertEqual(initial, current)
            source = "branespace.data_layer.common.authorization_journal.ceremony.acquisition.current:load"
            guard = "branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse:guard_current"
            case.assertGreater(statement_executions(cold, source_sites=(source,)), 0)
            case.assertEqual(statement_executions(warm, source_sites=(source,)), 0)
            case.assertEqual(statement_executions(warm, source_sites=(guard,)), 1)
            # New callers receive detached records, never the cached state.
            with case.assertRaises(TypeError):
                current.binding["connection_id"] = "foreign"
            again, _ = acquire()
            case.assertEqual(initial, again)
            if substituted:
                from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
                    CurrentCeremonyGraph,
                )

                with (
                    patch.object(
                        CurrentCeremonyGraph,
                        "_connection_creation",
                        side_effect=AuthorizationCeremonyUnavailable,
                    ),
                    case.assertRaises(AuthorizationCeremonyUnavailable),
                ):
                    acquire()
                return
            if foreign:
                import json
                import subprocess
                import sys

                generation = provider.local_changes.prompt_generation
                script = """import json,sqlite3,sys
path,identity=json.loads(sys.stdin.read())
with sqlite3.connect(path) as connection:
 connection.execute('UPDATE branes SET brane_type=? WHERE id=?',('fixture.invalid.authorization',identity))
"""
                subprocess.run(
                    [sys.executable, "-c", script],
                    input=json.dumps([str(provider.path), authorization.authorization_id]),
                    text=True,
                    check=True,
                    capture_output=True,
                    timeout=10,
                )
                case.assertEqual(provider.local_changes.prompt_generation, generation)
            else:
                with (
                    provider.session(readonly=False) as storage,
                    storage.transactions.transaction(),
                ):
                    from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
                        ProjectionAccess,
                    )

                    access = ProjectionAccess(storage._connection, "sqlite", None)
                    access.write(
                        "UPDATE branes SET brane_type=:kind WHERE id=:identity",
                        {
                            "kind": "fixture.invalid.authorization",
                            "identity": authorization.authorization_id,
                        },
                    )
            with case.assertRaises(AuthorizationCeremonyUnavailable):
                acquire()


def verify_changed_resource_guard_proof(case):
    """A changed final proof discards the guarded candidate on every adapter."""
    with case.ready_resource():
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        with provider.oauth_resource_session(expected_history=publication.history) as owner:
            before = owner.read_current(request)
            case.assertIsNotNone(owner._reader._retained)
            original_read = RefreshPhaseReader._read
            original_proof = observation.authorization_proof
            closures, minted, changed = [], [], []
            original_ceremony = observation.ResourcePhaseReader._ceremony

            def read(reader, *args, **kwargs):
                result = original_read(reader, *args, **kwargs)
                closures.append(kwargs.get("closure"))
                return result

            def proof(*args, **kwargs):
                result = original_proof(*args, **kwargs)
                if closures and not changed:
                    # Only the post-guard proof differs. This is a controlled
                    # dependency result, not a claim that an immutable native
                    # snapshot observes a foreign commit midway through it.
                    case.assertIsNotNone(result)
                    changed.append(True)
                    return replace(result, local_generation=result.local_generation + 1)
                return result

            def ceremony(*args, **kwargs):
                result = original_ceremony(*args, **kwargs)
                minted.append(result[0])
                return result

            with (
                patch.object(RefreshPhaseReader, "_read", read),
                patch.object(observation, "authorization_proof", proof),
                patch.object(observation.ResourcePhaseReader, "_ceremony", staticmethod(ceremony)),
            ):
                after = owner.read_current(request)
            case.assertEqual(changed, [True])
            case.assertEqual(len(closures), 2)
            case.assertIsNotNone(closures[0])
            case.assertIsNone(closures[1])
            case.assertEqual(len(minted), 2)
            case.assertIsNot(after._facts.ceremony, minted[0])
            case.assertIs(after._facts.ceremony, minted[1])
            case.assertEqual(after.current, before._facts.current)
            case.assertEqual(case.active_storage_leases(provider), 0)


def verify_foreign_write_before_resource_guard(case):
    """SQLite's final statement sees a real commit after the initial probe."""
    import json
    import subprocess
    import sys

    with case.ready_resource() as (authorization, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        with provider.oauth_resource_session(expected_history=publication.history) as owner:
            owner.read_current(request)
            case.assertIsNotNone(owner._reader._retained)
            original = RefreshPhaseReader._read
            closures, changed, guards = [], [], []
            generation = provider.local_changes.prompt_generation
            original_guard = reuse.guard_records

            def guard(*args, **kwargs):
                result = original_guard(*args, **kwargs)
                guards.append(result)
                return result

            def read(reader, *args, **kwargs):
                closure = kwargs.get("closure")
                closures.append(closure)
                if closure is not None and not changed:
                    # The completed first probe is one statement snapshot; the
                    # subsequent guard is another. This commit changes only a
                    # canonical graph row, so its direct-row guard still agrees.
                    script = """import json,sqlite3,sys
path,identity=json.loads(sys.stdin.read())
with sqlite3.connect(path) as connection:
 connection.execute('UPDATE branes SET brane_type=? WHERE id=?',('fixture.invalid.authorization',identity))
"""
                    subprocess.run(
                        [sys.executable, "-c", script],
                        input=json.dumps([str(provider.path), authorization.authorization_id]),
                        text=True,
                        check=True,
                        capture_output=True,
                        timeout=10,
                    )
                    changed.append(True)
                    case.assertEqual(provider.local_changes.prompt_generation, generation)
                return original(reader, *args, **kwargs)

            with (
                patch.object(RefreshPhaseReader, "_read", read),
                patch.object(reuse, "guard_records", guard),
                case.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                owner.read_current(request)
            case.assertEqual(changed, [True])
            case.assertEqual(guards, [True])
            case.assertEqual(len(closures), 2)
            case.assertIsNotNone(closures[0])
            case.assertIsNone(closures[1])
            case.assertTrue(owner._closed)
            case.assertEqual(case.active_storage_leases(provider), 0)
