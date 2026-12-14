"""Saved Profile lifecycle and canonical reads through selected native sessions."""

import inspect
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetValidationError,
    embedding_preset_snapshot_payload,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetRevisionConflict,
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.composition_presets.embedding_target import (
    ModelEmbeddingTargetPresetDeleted,
    ModelEmbeddingTargetPresetRevisionConflict,
    ModelEmbeddingTargetPresetService,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.profiles import test_saved_presets as tools_fixture
from tests.integration.agents.runs.composition import test_sequential_preset_v5_store as documents
from tests.integration.substrate.persistence import test_personal_turn_storage as turns_fixture
from tests.integration.substrate.persistence.test_direct_turn_storage import DirectTurnContract
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_profiles import prepare_profiles

TIME = "2026-10-06T12:00:00.000Z"
LATER = "2026-10-06T12:01:00.000Z"
ORIGIN = {"command_origin": "local.http", "actor_id": "local.node.operator"}
PRESET = "preset_" + "a" * 32
EMBEDDING = "embed_preset_" + "a" * 32
REVISION = "rev_" + "b" * 32


def embedding_document(name="Embeddings"):
    return ModelEmbeddingTargetPresetDocument(name, "example.embed", "example.model", "embedding-1")


class ProfileConfigurationContract:
    def initialize(self):
        turns_fixture.PersonalTurnContract.initialize(self)

    def args(self, scope=None):
        return turns_fixture.PersonalTurnContract.args(self, scope)

    @staticmethod
    def embedding_service(session):
        return ModelEmbeddingTargetPresetService(
            presets=session.embedding_presets,
            events=session.events,
            transactions=session.transactions,
        )

    @staticmethod
    def sequential_service(session, *, full=False, revision_factory=None):
        return SequentialAgentRunCompositionPresetService(
            presets=session.agent_profile_presets if full else session.sequential_presets,
            revision_use=session.sequential_revision_use,
            events=session.events,
            transactions=session.transactions,
            **({"revision_factory": revision_factory} if revision_factory else {}),
        )

    def embedding(self):
        with self.storage.session() as session:
            return (
                self.embedding_service(session)
                .create(
                    preset_id=EMBEDDING, document=embedding_document(), timestamp=TIME, **ORIGIN
                )
                .record
            )

    def sequential(self, *, full=False, preset_id=PRESET):
        with self.storage.session() as session:
            return (
                self.sequential_service(
                    session,
                    full=full,
                    revision_factory=lambda: (
                        REVISION if preset_id == PRESET else "rev_" + uuid4().hex
                    ),
                )
                .create(
                    preset_id=preset_id,
                    document=tools_fixture.document()
                    if full
                    else documents._document_v5(display_name="Current", selection_digit="a"),
                    timestamp=TIME,
                    **ORIGIN,
                )
                .record
            )

    def test_embedding_lifecycle_default_pin_cas_and_tombstone_survive_reopen(self):
        first = self.embedding()
        with self.storage.session() as session:
            service = self.embedding_service(session)
            self.assertFalse(
                service.create(
                    preset_id=EMBEDDING, document=first.document, timestamp=TIME, **ORIGIN
                ).changed
            )
            default = service.set_default(
                preset_id=EMBEDDING, expected_revision=first.revision, timestamp=TIME, **ORIGIN
            ).default
            second = service.replace(
                preset_id=EMBEDDING,
                expected_revision=first.revision,
                document=embedding_document("Renamed"),
                timestamp=LATER,
                **ORIGIN,
            ).record
            with self.assertRaises(ModelEmbeddingTargetPresetRevisionConflict):
                service.replace(
                    preset_id=EMBEDDING,
                    expected_revision=first.revision,
                    document=first.document,
                    timestamp=LATER,
                    **ORIGIN,
                )
            self.assertEqual(session.embedding_presets.get_default(), default)
        with self.storage.session() as session:
            self.assertEqual(session.embedding_presets.get(EMBEDDING), second)
            deleted = (
                self.embedding_service(session)
                .delete(
                    preset_id=EMBEDDING,
                    expected_revision=second.revision,
                    timestamp=LATER,
                    **ORIGIN,
                )
                .record
            )
            self.assertEqual(session.embedding_presets.get(EMBEDDING), deleted)
            self.assertIsNone(session.embedding_presets.get_default())
            self.assertEqual(
                session.embedding_presets.list_records(
                    limit=10, after_preset_id=None, include_deleted=False
                ),
                (),
            )
            with self.assertRaises(ModelEmbeddingTargetPresetDeleted):
                self.embedding_service(session).create(
                    preset_id=EMBEDDING, document=first.document, timestamp=LATER, **ORIGIN
                )

    def test_sequential_shared_default_keeps_full_function_tool_configuration(self):
        normal, tools = (
            self.sequential(),
            self.sequential(full=True, preset_id="preset_" + "1" * 32),
        )
        with self.storage.session() as session:
            full = self.sequential_service(session, full=True)
            default = full.set_default(
                preset_id=tools.preset_id,
                expected_revision=tools.revision,
                timestamp=TIME,
                **ORIGIN,
            ).default
            self.assertEqual(session.sequential_presets.get_default(), default)
            self.assertIsNone(session.sequential_presets.get(tools.preset_id))
            self.assertEqual(
                session.sequential_presets.list_records(
                    limit=1, after_preset_id=None, include_deleted=False
                ),
                (normal,),
            )
            self.assertEqual(session.agent_profile_presets.get(tools.preset_id), tools)
            changed = full.replace(
                preset_id=tools.preset_id,
                expected_revision=tools.revision,
                document=replace(tools.document, display_name="Renamed tools"),
                timestamp=LATER,
                **ORIGIN,
            ).record
            self.assertEqual(
                session.agent_profile_presets.get_default().preset_revision, changed.revision
            )
            self.assertEqual(
                session.agent_profile_presets.get(tools.preset_id).document.function_tool_bindings,
                tools.document.function_tool_bindings,
            )
            tombstone = full.delete(
                preset_id=tools.preset_id,
                expected_revision=changed.revision,
                timestamp=LATER,
                **ORIGIN,
            ).record
            self.assertEqual(session.agent_profile_presets.get(tools.preset_id), tombstone)
            self.assertIsNone(session.sequential_presets.get_default())

    def test_saved_revision_refuses_delete_while_canonical_turn_is_nonterminal(self):
        saved = self.sequential()
        turn = turns_fixture.PersonalTurnContract.create(self)
        with self.storage.session() as session:
            self.assertTrue(
                session.sequential_revision_use.has_nonterminal_for_preset_revision(
                    preset_id=saved.preset_id, preset_revision=saved.revision
                )
            )
            self.assertFalse(
                session.sequential_revision_use.has_nonterminal_for_preset_revision(
                    preset_id=saved.preset_id, preset_revision="rev_" + "f" * 32
                )
            )
            with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                self.sequential_service(session).delete(
                    preset_id=saved.preset_id,
                    expected_revision=saved.revision,
                    timestamp=LATER,
                    **ORIGIN,
                )
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET preset_revision="
                + self.placeholder
                + " WHERE turn_id="
                + self.placeholder,
                ("rev_" + "e" * 32, turn.turn_id),
            )
        with (
            self.assertRaises((ValueError, ConversationStorageError)),
            self.storage.session() as session,
        ):
            session.sequential_revision_use.has_nonterminal_for_preset_revision(
                preset_id=saved.preset_id, preset_revision=saved.revision
            )

    def _assert_terminal_shape_cannot_release(self, fault):
        saved = self.sequential()
        turn = turns_fixture.PersonalTurnContract.create(self)
        payload = {
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "schema_version": 1,
            "previous_revision": 1,
            "reason_code": "operator_cancelled",
            "dispatched": False,
        }
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_TURN_EVENT_SOURCE,
        )

        event_type, source, actor = (
            "kernel.conversation.turn.cancelled",
            AGENT_SESSION_TURN_EVENT_SOURCE,
            "local.node.operator",
        )
        if fault == "wrong_source":
            source, actor, payload = (
                "invalid.fixture.source",
                "invalid.fixture.actor",
                {"turn_id": turn.turn_id},
            )
        elif fault == "wrong_actor":
            actor = "invalid.fixture.actor"
        elif fault == "wrong_revision":
            payload["previous_revision"] = 2
        elif fault == "incomplete":
            del payload["conversation_id"]
        elif fault == "no_dispatch":
            event_type = "kernel.conversation.turn.failed"
        else:
            raise AssertionError(fault)
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=event_type, source=source, actor_id=actor, payload=payload
            )
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id=" + self.placeholder,
                (turn.turn_id,),
            )
        with (
            self.assertRaises((ValueError, ConversationStorageError)),
            self.storage.session() as session,
        ):
            session.sequential_revision_use.has_nonterminal_for_preset_revision(
                preset_id=saved.preset_id, preset_revision=saved.revision
            )
        with (
            self.assertRaises((ValueError, ConversationStorageError)),
            self.storage.session() as session,
        ):
            self.sequential_service(session).delete(
                preset_id=saved.preset_id,
                expected_revision=saved.revision,
                timestamp=LATER,
                **ORIGIN,
            )
        with self.storage.session() as session:
            self.assertEqual(session.sequential_presets.get(saved.preset_id), saved)

    def test_terminal_shaped_event_from_wrong_source_cannot_release_missing_turn(self):
        self._assert_terminal_shape_cannot_release("wrong_source")

    def test_terminal_from_wrong_actor_cannot_release_missing_turn(self):
        self._assert_terminal_shape_cannot_release("wrong_actor")

    def test_terminal_with_wrong_revision_cannot_release_missing_turn(self):
        self._assert_terminal_shape_cannot_release("wrong_revision")

    def test_incomplete_terminal_cannot_release_missing_turn(self):
        self._assert_terminal_shape_cannot_release("incomplete")

    def test_failure_without_dispatch_cannot_release_missing_turn(self):
        self._assert_terminal_shape_cannot_release("no_dispatch")

    def test_terminal_turn_releases_exact_revision_fence(self):
        saved = self.sequential()
        turn = turns_fixture.PersonalTurnContract.create(self)
        turns_fixture.PersonalTurnContract._cancel_for_history(self, turn)
        # A deleted terminal conversation may legitimately have no mutable turn row.
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id=" + self.placeholder,
                (turn.turn_id,),
            )
        with self.storage.session() as session:
            self.assertFalse(
                session.sequential_revision_use.has_nonterminal_for_preset_revision(
                    preset_id=saved.preset_id,
                    preset_revision=saved.revision,
                )
            )
            deleted = (
                self.sequential_service(session)
                .delete(
                    preset_id=saved.preset_id,
                    expected_revision=saved.revision,
                    timestamp=LATER,
                    **ORIGIN,
                )
                .record
            )
            self.assertEqual(session.sequential_presets.get(saved.preset_id), deleted)

    def test_duplicate_creation_or_replacement_without_predecessor_is_not_current(self):
        first = self.embedding()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.model.embedding_target_preset.created",
                source="kernel.model.embedding_target_presets",
                actor_id="local.node.operator",
                payload=embedding_preset_snapshot_payload(first, command_origin="local.http"),
            )
        with (
            self.assertRaises(
                (ModelEmbeddingTargetPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.embedding_presets.get(first.preset_id)
        missing = replace(first, preset_id="embed_preset_" + "f" * 32, revision="rev_" + "c" * 32)
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.model.embedding_target_preset.replaced",
                source="kernel.model.embedding_target_presets",
                actor_id="local.node.operator",
                payload=embedding_preset_snapshot_payload(missing, command_origin="local.http"),
            )
            session.embedding_presets.create(
                preset_id=missing.preset_id,
                document=missing.document,
                revision="rev_" + "c" * 32,
                timestamp=TIME,
            )
        with (
            self.assertRaises(
                (ModelEmbeddingTargetPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.embedding_presets.get(missing.preset_id)

    def test_missing_or_inactive_embedding_projection_cannot_hide_latest_fact(self):
        first = self.embedding()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE model_embedding_target_presets SET status='deleted',deleted_at=updated_at WHERE preset_id="
                + self.placeholder,
                (first.preset_id,),
            )
        with (
            self.assertRaises(
                (ModelEmbeddingTargetPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.embedding_presets.list_records(
                limit=1, after_preset_id=None, include_deleted=False
            )
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM model_embedding_target_presets WHERE preset_id=" + self.placeholder,
                (first.preset_id,),
            )
        with (
            self.assertRaises(
                (ModelEmbeddingTargetPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.embedding_presets.get(first.preset_id)

    def test_missing_sequential_projection_and_default_fail_closed(self):
        first = self.sequential()
        with self.storage.session() as session:
            self.sequential_service(session).set_default(
                preset_id=first.preset_id,
                expected_revision=first.revision,
                timestamp=TIME,
                **ORIGIN,
            )
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM agent_run_sequential_composition_preset_default"
            )
        with (
            self.assertRaises(
                (SequentialAgentRunCompositionPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.sequential_presets.get_default()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM agent_run_sequential_composition_presets WHERE preset_id="
                + self.placeholder,
                (first.preset_id,),
            )
        with (
            self.assertRaises(
                (SequentialAgentRunCompositionPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.sequential_presets.list_records(
                limit=1, after_preset_id=None, include_deleted=False
            )

    def test_wrong_event_source_is_rejected_and_mutation_failure_rolls_back_event(self):
        with self.storage.session() as session:
            service = self.embedding_service(session)
            with (
                patch.object(
                    session.embedding_presets,
                    "create",
                    side_effect=ValueError("injected native write rejection"),
                ),
                self.assertRaises(ValueError),
            ):
                service.create(
                    preset_id=EMBEDDING, document=embedding_document(), timestamp=TIME, **ORIGIN
                )
            self.assertIsNone(session.embedding_presets.get(EMBEDDING))
        record = self.embedding()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.model.embedding_target_preset.replaced",
                source="unrelated.owner",
                actor_id="local.node.operator",
                payload=embedding_preset_snapshot_payload(record, command_origin="local.http"),
            )
        with (
            self.assertRaises(
                (ModelEmbeddingTargetPresetValidationError, ConversationStorageError)
            ),
            self.storage.session() as session,
        ):
            session.embedding_presets.get(EMBEDDING)


class SQLiteProfileConfigurationTests(ProfileConfigurationContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.initialize()


class PostgreSQLProfileConfigurationTests(
    ProfileConfigurationContract, restore_fixture.PostgreSQLRestoreFixture
):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial = session.history.current()
        self.storage = self.provider(initial)
        self.initialize()


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleProfileConfigurationTests(unittest.TestCase):
    """Existing owners and app commands; full sequential execution is a later slice."""

    setUp = prepare_profiles
    preset_values = DirectTurnContract.preset_values
    embedding_service = staticmethod(ProfileConfigurationContract.embedding_service)
    embedding = ProfileConfigurationContract.embedding

    def test_selected_preset_commands_preserve_revision_default_pagination_and_tombstone(self):
        DirectTurnContract.test_selected_preset_commands_preserve_revision_default_pagination_and_tombstone(
            self
        )

    test_preset_lost_acknowledgement_is_not_reclassified_and_can_be_inspected = (
        DirectTurnContract.test_preset_lost_acknowledgement_is_not_reclassified_and_can_be_inspected
    )

    def test_preset_commands_do_not_bypass_explicit_falsy_provider_or_origin_policy(self):
        DirectTurnContract.test_preset_commands_do_not_bypass_explicit_falsy_provider_or_origin_policy(
            self
        )

    test_preset_owner_cas_history_default_and_delete = (
        DirectTurnContract.test_preset_owner_cas_history_default_and_delete
    )

    def test_embedding_lifecycle_default_pin_cas_and_tombstone_survive_reopen(self):
        ProfileConfigurationContract.test_embedding_lifecycle_default_pin_cas_and_tombstone_survive_reopen(
            self
        )

    def test_duplicate_creation_or_replacement_without_predecessor_is_not_current(self):
        ProfileConfigurationContract.test_duplicate_creation_or_replacement_without_predecessor_is_not_current(
            self
        )

    def test_wrong_event_source_is_rejected_and_mutation_failure_rolls_back_event(self):
        ProfileConfigurationContract.test_wrong_event_source_is_rejected_and_mutation_failure_rolls_back_event(
            self
        )

    def profiles(self, session):
        return (
            (
                session.presets,
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                ),
                AgentRunCompositionPresetDocument(**self.preset_values()),
                PRESET,
            ),
            (
                session.embedding_presets,
                self.embedding_service(session),
                embedding_document(),
                EMBEDDING,
            ),
        )

    def test_public_port_parameters_and_defaults_match(self):
        from branespace.kernel.ports.agents.agent_run_composition_presets import (
            AgentRunCompositionPresetStore,
        )
        from branespace.kernel.ports.models.model_embedding_target_presets import (
            ModelEmbeddingTargetPresetStore,
        )

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        with self.storage.session() as session:
            for port, store in (
                (AgentRunCompositionPresetStore, session.presets),
                (ModelEmbeddingTargetPresetStore, session.embedding_presets),
            ):
                for name, method in vars(port).items():
                    if not name.startswith("_") and callable(method):
                        self.assertEqual(shape(getattr(store, name)), shape(method))

    def test_unicode_byte_boundaries_and_selection_text_survive_reopen(self):
        expected = []
        with self.storage.session() as session:
            for _, service, document, preset_id in self.profiles(session):
                values = {
                    name: "界" * 85
                    for name in document.__dataclass_fields__
                    if name != "display_name"
                }
                document = replace(document, display_name="🙂" * 32, **values)
                expected.append(
                    service.create(
                        preset_id=preset_id, document=document, timestamp=TIME, **ORIGIN
                    ).record
                )
                with self.assertRaises(ValueError):
                    replace(document, display_name="🙂" * 32 + "x")
                with self.assertRaises(ValueError):
                    replace(document, **{next(iter(values)): "界" * 85 + "x"})
        with self.storage.session() as session:
            for (store, _, _, preset_id), value in zip(
                self.profiles(session), expected, strict=True
            ):
                self.assertEqual(store.get(preset_id), value)

    def test_mutations_require_owned_writer_and_reject_read_snapshot(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with self.storage.session() as session:
            for store, _, document, preset_id in self.profiles(session):
                values = dict(
                    preset_id=preset_id, document=document, revision=REVISION, timestamp=TIME
                )
                with self.assertRaises(TransactionScopeError):
                    store.create(**values)
                with session.read_snapshot(), self.assertRaises(TransactionScopeError):
                    store.create(**values)
                foreign = type(store)(session.connection, OracleUnitOfWork(session.connection))
                with session.transaction(), self.assertRaises(TransactionScopeError):
                    foreign.create(**values)
            self.assertEqual(session.events.head_sequence(), 0)

    def test_read_snapshot_rejects_a_foreign_connection(self):
        with (
            self.storage.session() as session,
            self.storage.session() as other,
            session.read_snapshot(),
        ):
            for store, _, _, preset_id in self.profiles(session):
                foreign = type(store)(other.connection, session.transactions)
                with (
                    self.subTest(store=type(store).__name__),
                    self.assertRaises(TransactionScopeError),
                ):
                    foreign.get(preset_id)

    def test_model_default_read_cannot_mix_concurrent_delete(self):
        from branespace.data_layer.oracle.agents.profiles import model_only

        with self.storage.session() as session:
            _, service, document, preset_id = self.profiles(session)[0]
            first = service.create(
                preset_id=preset_id, document=document, timestamp=TIME, **ORIGIN
            ).record
            expected = service.set_default(
                preset_id=preset_id, expected_revision=first.revision, timestamp=TIME, **ORIGIN
            ).default
            native_row, changed = model_only.row, False

            def after_default(*args, **kwargs):
                nonlocal changed
                value = native_row(*args, **kwargs)
                if not changed and args[1].startswith("SELECT preset_id,preset_revision,set_at"):
                    changed = True
                    with self.storage.session() as writer:
                        self.profiles(writer)[0][1].delete(
                            preset_id=preset_id,
                            expected_revision=first.revision,
                            timestamp=LATER,
                            **ORIGIN,
                        )
                return value

            with patch.object(model_only, "row", side_effect=after_default):
                self.assertEqual(session.presets.get_default(), expected)
            self.assertTrue(changed)
            self.assertIsNone(session.presets.get_default())

    def test_embedding_read_cannot_mix_fact_and_concurrent_projection(self):
        first = self.embedding()
        with self.storage.session() as session:
            native_projection, changed = session.embedding_presets._projection, False

            def after_fact(preset_id):
                nonlocal changed
                if not changed:
                    changed = True
                    with self.storage.session() as writer:
                        self.embedding_service(writer).replace(
                            preset_id=EMBEDDING,
                            expected_revision=first.revision,
                            document=embedding_document("Updated"),
                            timestamp=LATER,
                            **ORIGIN,
                        )
                return native_projection(preset_id)

            with patch.object(session.embedding_presets, "_projection", side_effect=after_fact):
                self.assertEqual(session.embedding_presets.get(EMBEDDING), first)
            self.assertEqual(
                session.embedding_presets.get(EMBEDDING).document.display_name, "Updated"
            )

    def test_concurrent_replacements_admit_only_one_expected_revision(self):
        for index in range(2):
            with self.storage.session() as session:
                _, service, document, preset_id = self.profiles(session)[index]
                first = service.create(
                    preset_id=preset_id, document=document, timestamp=TIME, **ORIGIN
                ).record
                before = session.events.head_sequence()
            barrier = Barrier(2, timeout=5)

            def replace_once(
                name,
                *,
                index=index,
                barrier=barrier,
                preset_id=preset_id,
                first=first,
                document=document,
            ):
                with self.storage.session() as writer:
                    service = self.profiles(writer)[index][1]
                    barrier.wait()
                    try:
                        service.replace(
                            preset_id=preset_id,
                            expected_revision=first.revision,
                            document=replace(document, display_name=name),
                            timestamp=LATER,
                            **ORIGIN,
                        )
                    except (
                        AgentRunCompositionPresetRevisionConflict,
                        ModelEmbeddingTargetPresetRevisionConflict,
                    ):
                        return "conflict"
                    return "changed"

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = tuple(pool.map(replace_once, ("First writer", "Second writer")))
            self.assertCountEqual(outcomes, ("changed", "conflict"))
            with self.storage.session() as session:
                self.assertEqual(session.events.head_sequence(), before + 1)

    def test_missing_embedding_projection_and_default_fail_closed(self):
        from branespace.data_layer.oracle.database.statements import execute

        first = self.embedding()
        with self.storage.session() as session:
            self.embedding_service(session).set_default(
                preset_id=EMBEDDING, expected_revision=first.revision, timestamp=TIME, **ORIGIN
            )
            with session.transaction():
                execute(session.connection, "DELETE FROM model_embedding_target_preset_default")
            with self.assertRaises(ModelEmbeddingTargetPresetValidationError):
                session.embedding_presets.get_default()
            with session.transaction():
                execute(session.connection, "DELETE FROM model_embedding_target_presets")
            for read in (
                lambda: session.embedding_presets.get(EMBEDDING),
                lambda: session.embedding_presets.list_records(
                    limit=1, after_preset_id=None, include_deleted=False
                ),
            ):
                with self.assertRaises(ModelEmbeddingTargetPresetValidationError):
                    read()

    def test_pagination_skips_tombstones_and_keeps_canonical_heads(self):
        with self.storage.session() as session:
            for store, service, document, first_id in self.profiles(session):
                prefix = first_id[:-32]
                ids = [prefix + str(index) * 32 for index in range(4)]
                for preset_id in reversed(ids):
                    first = service.create(
                        preset_id=preset_id, document=document, timestamp=TIME, **ORIGIN
                    ).record
                    if preset_id < ids[2]:
                        service.delete(
                            preset_id=preset_id,
                            expected_revision=first.revision,
                            timestamp=LATER,
                            **ORIGIN,
                        )
                self.assertEqual(
                    tuple(
                        value.preset_id
                        for value in store.list_records(
                            limit=1, after_preset_id=None, include_deleted=False
                        )
                    ),
                    (ids[2],),
                )
                self.assertEqual(
                    tuple(
                        value.preset_id
                        for value in store.list_records(
                            limit=1, after_preset_id=ids[2], include_deleted=False
                        )
                    ),
                    (ids[3],),
                )
                self.assertEqual(
                    tuple(
                        value.preset_id
                        for value in store.list_records(
                            limit=10, after_preset_id=None, include_deleted=True
                        )
                    ),
                    tuple(ids),
                )
                for limit in (True, 0, 102):
                    with self.assertRaises(ValueError):
                        store.list_records(limit=limit, after_preset_id=None, include_deleted=False)
                with self.assertRaises(ValueError):
                    store.list_records(limit=1, after_preset_id=None, include_deleted=1)
                if store is session.presets:
                    heads = store.list_latest_events(limit=10, after_preset_id=None)
                    self.assertEqual(
                        tuple(value.payload["preset_id"] for value in heads), tuple(ids)
                    )
                    self.assertTrue(heads[0].event_type.endswith(".deleted"))
                    self.assertEqual(store.latest_event(ids[0]), heads[0])

    def test_malformed_canonical_inventory_key_is_not_hidden_by_pagination(self):
        with self.storage.session() as session:
            for _, service, document, preset_id in self.profiles(session):
                service.create(preset_id=preset_id, document=document, timestamp=TIME, **ORIGIN)
            for malformed in ("0", True, [EMBEDDING], EMBEDDING + "extra", None):
                # Roll back each injected fact so the next type is independently observable.
                with (
                    self.subTest(key=type(malformed).__name__),
                    self.assertRaisesRegex(RuntimeError, "discard injected fact"),
                    session.transaction(),
                ):
                    event = session.events.append(
                        event_type="kernel.model.embedding_target_preset.created",
                        source="kernel.model.embedding_target_presets",
                        actor_id=ORIGIN["actor_id"],
                        payload={"preset_id": malformed},
                    )
                    with self.assertRaises(ModelEmbeddingTargetPresetValidationError):
                        session.embedding_presets.list_records(
                            limit=1, after_preset_id=EMBEDDING, include_deleted=False
                        )
                    model_event = session.events.append(
                        event_type="kernel.agent_run.composition_preset.created",
                        source="kernel.agent_run.composition_presets",
                        actor_id=ORIGIN["actor_id"],
                        payload={"preset_id": malformed},
                    )
                    self.assertEqual(
                        session.presets.list_latest_events(limit=1, after_preset_id=PRESET),
                        (model_event,),
                    )
                    self.assertGreater(model_event.sequence, event.sequence)
                    raise RuntimeError("discard injected fact")
