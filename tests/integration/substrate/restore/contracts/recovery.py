"""Native replacement boundaries and readback after history publication."""

import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import CoreHistoryTransition, CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError


def history_transition(identity, history, departed, head):
    return CoreHistoryTransition(
        identity,
        str(uuid4()),
        "3" * 64,
        departed.history_id,
        departed.generation,
        history.history_id,
        head.id,
        head.sequence,
        str(uuid4()),
        2_000_000_001,
        "4" * 64,
        "5" * 64,
        "6" * 64,
        "7" * 64,
        permanent_exclusions_digest(()),
        history.anchor_id,
        history.anchor_digest,
    )


def require_replacement_history(case, restoration_type, *, first_effect):
    history = case.enroll()
    provider = case.provider(history)
    key = dict(scope_type="test", scope_id="restore", key="document")
    with provider.session() as session, session.transaction():
        session.settings_registry.set_value(
            **key, value={"body": "Unicode 🧠", "empty": "", "missing": None}
        )
    namespace = case.bound_namespace(history)
    departed = namespace.drain()
    restoration = restoration_type(
        case.operator, case.runtime, case.revision, expected_history=history
    )
    home = Path(case.enterContext(tempfile.TemporaryDirectory()))
    with restoration.capture(
        expected_history=history,
        departed=departed,
        native_tool_directory=None,
        archive_path=home / "backup",
    ) as backup:
        case.assertEqual(backup.object_roster, ())
    namespace.resume_after_drain()
    with provider.session() as session, session.transaction():
        session.settings_registry.set_value(**key, value={"body": "newer"})
        newer = session.events.append(
            event_type="test.newer.fact",
            actor_id=None,
            source="test",
            payload={"value": "not replayed"},
        )
    departed = namespace.drain()
    boundary = (
        backup.fingerprint.history.history_id,
        backup.fingerprint.event_id,
        backup.fingerprint.event_sequence,
    )
    with restoration.capture(
        expected_history=history,
        departed=departed,
        native_tool_directory=None,
        archive_path=home / "safety",
        boundary=boundary,
    ) as current:
        retention = current.retention
    transition = replace(
        case.transition(history, departed),
        backup_event_id=backup.fingerprint.event_id,
        backup_event_sequence=backup.fingerprint.event_sequence,
        backup_digest=backup.archive_digest,
        fingerprint_digest=backup.fingerprint.digest,
        tail_digest=retention.tail_digest,
        review_digest=retention.review_digest,
        exclusions_digest=retention.exclusions_digest,
    )
    with restoration.restoration(expected_history=history, departed=departed) as lease:
        with lease.prepare_replacement(
            native_tool_directory=None,
            archive_path=home / "backup",
            archive_digest=backup.archive_digest,
            fingerprint=backup.fingerprint,
            tool_version=backup.tool_version,
        ) as prepared:
            case.assertEqual(prepared.replace(), backup.fingerprint)
        admission = lease.publish_history(transition, retention)
    restoration.verify_publication(admission, retention)
    stamp = restoration.finish_restoration(transition, admission)
    case.assertEqual(stamp.history_id, transition.history_id)
    with case.provider(admission).session() as session, session.read_snapshot():
        case.assertIsNone(session.events.get_event(newer.id))
        case.assertEqual(session.settings_registry.get(**key).value["body"], "Unicode 🧠")
        case.assertEqual(session.history.current(), admission)
    with case.assertRaises(CoreStorageUnavailable), provider.session():
        case.fail("old history reopened after restoration")

    # The receipt still matches after drain. Reject the phase before changing
    # connectivity or refreshing runtime privileges.
    current = case.bound_namespace(admission)
    case.assertEqual(current.drain(), stamp)
    with patch(first_effect) as effect:
        with case.assertRaises(NamespaceAdmissionError):
            restoration.finish_restoration(transition, admission)
        effect.assert_not_called()
    case.assertEqual(current.inspect(), (stamp, "draining"))

    # The receipt is also stale after general admission resumes in the next generation.
    resumed = current.resume_after_drain()
    case.assertEqual(resumed, replace(stamp, generation=stamp.generation + 1))
    with patch(first_effect) as effect:
        with case.assertRaises(NamespaceAdmissionError):
            restoration.finish_restoration(transition, admission)
        effect.assert_not_called()
    case.assertEqual(current.inspect(), (resumed, "ready"))


def require_service_thread_handoff(case):
    from concurrent.futures import ThreadPoolExecutor

    service = case.namespace.start_service()
    case.addCleanup(service.close)

    def admitted():
        with (
            case.provider().session() as session,
            service.admission(session),
            session.transaction() as scope,
        ):
            service.validate_transaction(session, scope)
            return session.events.head_sequence()

    with ThreadPoolExecutor(max_workers=1) as caller:
        case.assertGreaterEqual(caller.submit(admitted).result(), 0)
        caller.submit(service.close).result()
        with case.assertRaises(NamespaceAdmissionError):
            caller.submit(admitted).result()
    replacement = case.namespace.start_service()
    case.addCleanup(replacement.close)
    case.assertGreater(replacement.stamp.generation, service.stamp.generation)


def require_drained_writer_exclusion(case):
    first = case.namespace.start_service()
    case.addCleanup(first.close)
    with case.assertRaises(NamespaceAdmissionError):
        case.namespace.start_service()
    with case.provider().session() as session, first.admission(session):
        case.namespace.drain()
        with case.assertRaises(NamespaceAdmissionError), case.namespace.maintenance():
            case.fail("DDL overtook an admitted disclosure")
        with session.transaction() as scope, case.assertRaises(NamespaceAdmissionError):
            first.validate_transaction(session, scope)
    first.close()
    case.namespace.resume_after_drain()
    second = case.namespace.start_service()
    case.addCleanup(second.close)
    case.assertGreater(second.stamp.generation, first.stamp.generation)


def require_held_archive(case, lease, path, artifact, prepare_replacement):
    with (
        case.assertRaises(CoreStorageUnavailable),
        prepare_replacement(
            lease,
            archive_path=path,
            expected_archive_digest="0" * 64,
            expected_fingerprint=artifact.fingerprint,
        ),
    ):
        case.fail("a corrupt archive was prepared")
    with prepare_replacement(
        lease,
        archive_path=path,
        expected_archive_digest=artifact.archive_digest,
        expected_fingerprint=artifact.fingerprint,
    ) as prepared:
        path.write_bytes(b"replaced after preparation")
        case.assertEqual(prepared.replace(), artifact.fingerprint)
        with case.assertRaises(CoreStorageUnavailable):
            prepared.replace()
