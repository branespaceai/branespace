"""Portable fixed resource reads through the selected provider's public port."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.permissions.commands import revoke_permission
from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.authorization_journal.resource.observation import (
    ResourcePhaseReader,
)
from branespace.data_layer.common.authorization_journal.source.inputs import (
    CurrentInputEvidenceUnavailable,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.external_authorizations.resources import OAuthResourceReadRequest
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def request_for(case):
    publication = case.runtime._publication_metadata
    return OAuthResourceReadRequest(
        connection_type_id=case.connection.connection_type_id,
        invocation_id=str(uuid4()),
        caller_plugin_id=case.source_id.rsplit(".", 1)[0],
        capability_name="document.read",
        plugin_ids=tuple(item[0] for item in publication.activation_namespace),
        runtime_cursor=publication.cursor,
    )


def verify_closed_resource_read(case):
    with case.ready_resource() as (authorization, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        with (
            provider.oauth_resource_session(expected_history=publication.history) as owner,
            patch.object(
                ResourcePhaseReader,
                "confirm",
                side_effect=AssertionError(
                    "Closed acquisition must not enter a generic callback confirmation"
                ),
            ),
        ):
            first = owner.read_current(request)
            first.require_issued()
            case.assertEqual(first.history, publication.history)
            case.assertEqual(first.current.authorization_id, authorization.authorization_id)
            case.assertEqual(len(first.permissions), 1)
            case.assertIsNone(first.invocation)
            case.assertEqual(case.active_storage_leases(provider), 0)
            first.require_permissions_selector(request.caller_plugin_id, request.capability_name)
            first.require_runtime_cursor(request.runtime_cursor)
            with case.assertRaises(AuthorizationCeremonyUnavailable):
                first.require_permissions_selector("another.plugin", request.capability_name)

            second = owner.read_current(request)
            case.assertEqual(second.current.authorization_id, authorization.authorization_id)
            case.assertEqual(case.active_storage_leases(provider), 0)
            with case.assertRaises(TransactionScopeError):
                first.require_issued()
            owner.discard_retained_facts()
            with case.assertRaises(TransactionScopeError):
                second.require_issued()
            reacquired = owner.read_current(request)
            case.assertEqual(reacquired.current.authorization_id, authorization.authorization_id)
            case.assertEqual(case.active_storage_leases(provider), 0)

            # Exact logical ownership is rejected before borrowing any transport.
            native_phase = (
                "_resource_read_phase"
                if hasattr(provider, "_resource_read_phase")
                else "phase_session"
            )
            with patch.object(
                type(provider),
                native_phase,
                side_effect=AssertionError("Invalid logical ownership borrowed a native transport"),
            ):
                with case.assertRaises(TransactionScopeError):
                    owner.read_current(replace(request, invocation_id=str(uuid4())))
                with (
                    ThreadPoolExecutor(max_workers=1) as executor,
                    case.assertRaises(TransactionScopeError),
                ):
                    executor.submit(owner.read_current, request).result()

            revoked = revoke_permission(
                home=case.home,
                storage_provider=provider,
                caller_plugin_id=request.caller_plugin_id,
                capability_name=request.capability_name,
                risk_class=case.resource_risk_class,
                command_origin="local.cli",
            )
            case.assertEqual(revoked.status, "revoked")
            current = owner.read_current(request)
            case.assertEqual(current.permissions, ())
            case.assertEqual(case.active_storage_leases(provider), 0)
        with case.assertRaises(TransactionScopeError):
            current.require_issued()
        with case.assertRaises(TransactionScopeError):
            owner.read_current(request)


def verify_closed_read_failure(case):
    with case.ready_resource() as (_, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        with provider.oauth_resource_session(expected_history=publication.history) as owner:
            original = ResourcePhaseReader.acquire
            acquired = []
            failure = ValueError("synthetic fixed acquisition failure")

            def fail(reader, session, **values):
                result = original(reader, session, **values)
                acquired.append(result)
                raise failure

            with (
                patch.object(ResourcePhaseReader, "acquire", fail),
                case.assertRaises(ValueError) as raised,
            ):
                owner.read_current(request)
            case.assertIs(raised.exception, failure)
            case.assertEqual(len(acquired), 1)
            case.assertEqual(case.active_storage_leases(provider), 0)
            with case.assertRaises(TransactionScopeError):
                owner.read_current(request)


def verify_closed_read_cleanup(case):
    with case.ready_resource() as (_, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        native_phase = (
            "_resource_read_phase" if hasattr(provider, "_resource_read_phase") else "phase_session"
        )
        original = getattr(type(provider), native_phase)

        for latched in (False, True):
            reached = []
            failure = RuntimeError("synthetic completed lease cleanup failure")

            @contextmanager
            def fail_cleanup(
                native, *, latched=latched, reached=reached, failure=failure, **options
            ):
                with original(native, **options) as session:
                    yield session
                reached.append(latched)
                if latched:
                    session._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                else:
                    raise failure

            with (
                case.subTest(latched=latched),
                provider.oauth_resource_session(expected_history=publication.history) as owner,
            ):
                error = AuthorizationCeremonyUnavailable if latched else RuntimeError
                with (
                    patch.object(type(provider), native_phase, fail_cleanup),
                    case.assertRaises(error) as raised,
                ):
                    owner.read_current(request)
                case.assertEqual(reached, [latched])
                if not latched:
                    case.assertIs(raised.exception, failure)
                case.assertEqual(case.active_storage_leases(provider), 0)
                with case.assertRaises(TransactionScopeError):
                    owner.read_current(request)

        original_confirmation = type(provider).phase_session
        confirmation_cleanup = []

        @contextmanager
        def latch_confirmation_cleanup(native, **options):
            with original_confirmation(native, **options) as session:
                yield session
            session._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
            confirmation_cleanup.append(True)

        with provider.oauth_resource_session(expected_history=publication.history) as owner:
            facts = owner.read_current(request)
            reader = owner._reader
            with (
                patch.object(type(provider), "phase_session", latch_confirmation_cleanup),
                case.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                reader.confirm(
                    provider,
                    facts._facts,
                    plugin_ids=request.plugin_ids,
                    cursor=facts.runtime_cursor,
                )
            case.assertEqual(confirmation_cleanup, [True])
            case.assertTrue(reader._closed)
            case.assertEqual(case.active_storage_leases(provider), 0)


def verify_cold_resource_evidence(case):
    with case.ready_resource() as (_, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        original = ProjectionAccess.read
        for defect in ("missing_relation", "duplicate_roots", "changed_root"):
            changed = []

            def corrupt(access, *args, defect=defect, changed=changed, **kwargs):
                rows = original(access, *args, **kwargs)
                role = "input_relations" if defect == "missing_relation" else "resource_input_roots"
                selected = [row for row in rows if row["record_role"] == role]
                if not selected:
                    return rows
                changed.append(defect)
                if defect == "missing_relation":
                    return tuple(row for row in rows if row["record_role"] != role)
                if defect == "duplicate_roots":
                    return (*rows, dict(selected[0]))
                return tuple(
                    row | {"resource_root_selection_id": str(uuid4())}
                    if row["record_role"] == role
                    else row
                    for row in rows
                )

            with (
                case.subTest(defect=defect),
                provider.oauth_resource_session(expected_history=publication.history) as owner,
                patch.object(ProjectionAccess, "read", corrupt),
                case.assertRaises(
                    (AuthorizationCeremonyUnavailable, CurrentInputEvidenceUnavailable)
                ),
            ):
                owner.read_current(request)
            case.assertEqual(changed, [defect])
            case.assertEqual(case.active_storage_leases(provider), 0)


def verify_closed_permission_evidence(case):
    with case.ready_resource() as (_, _vault):
        publication = case.runtime._publication_metadata
        provider, request = publication.storage_provider, request_for(case)
        original = ProjectionAccess.read
        for defect in ("missing_projection", "invalid_canonical", "duplicate_candidate"):
            changed = []

            def corrupt(access, *args, defect=defect, changed=changed, **kwargs):
                rows = original(access, *args, **kwargs)
                selected = [row for row in rows if row["record_role"] == "permission_facts"]
                if not selected:
                    return rows
                changed.append(defect)
                if defect == "duplicate_candidate":
                    return (*rows, dict(selected[0]))
                field, value = (
                    ("p_caller_plugin_id", None)
                    if defect == "missing_projection"
                    else ("e_payload_json", "{}")
                )
                return tuple(
                    row | {"resource_permission_" + field: value}
                    if row["record_role"] == "permission_facts"
                    else row
                    for row in rows
                )

            with (
                case.subTest(defect=defect),
                provider.oauth_resource_session(expected_history=publication.history) as owner,
                patch.object(ProjectionAccess, "read", corrupt),
                case.assertRaises(PermissionGrantReadError),
            ):
                owner.read_current(request)
            case.assertEqual(changed, [defect])
            case.assertEqual(case.active_storage_leases(provider), 0)
