"""One selected native resource closure: warm, committed change and corruption."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections import set_global_default_connection
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader
from branespace.data_layer.authorization_journal.resource.retention import copy_facts
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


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
        with patch.object(
            RefreshPhaseReader, "_read", autospec=True, side_effect=original
        ) as payload:
            try:
                with case.assertRaises(ConsumerAbort):
                    acquire(abort=True)
                case.assertIsNone(reader._retained)
                case.assertEqual(payload.call_count, 1)
                payload.reset_mock()
                first = acquire(mutate_returned=True)
                case.assertEqual(payload.call_count, 2)  # entry and independent exit
                case.assertEqual(len(first.permissions), 1)
                # The detached retained representation must be supported even
                # on the two adapters deliberately using fresh-row fallback.
                case.assertEqual(
                    copy_facts(first, first.storage_observation).frontier, first.frontier
                )
                native_clock = reader._reader._components.mutation_revision is not None
                if native_clock:
                    case.assertIsNotNone(reader._retained)
                payload.reset_mock()
                warm = acquire()
                case.assertTrue(warm.ceremony.rows)
                case.assertEqual(warm.frontier, first.frontier)
                case.assertIsNot(warm.storage_observation, first.storage_observation)
                case.assertEqual(payload.call_count, 0 if native_clock else 2)

                # A separate ordinary committed writer changes an actual raw
                # grant dependency; the cached ACTIVE fact must disappear.
                case.assertEqual(revoke_permission(**grant_args).status, "revoked")
                payload.reset_mock()
                revoked = acquire()
                case.assertEqual(revoked.permissions, ())
                case.assertEqual(payload.call_count, 2)
                payload.reset_mock()
                case.assertEqual(acquire().permissions, ())
                case.assertEqual(payload.call_count, 0 if native_clock else 2)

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
