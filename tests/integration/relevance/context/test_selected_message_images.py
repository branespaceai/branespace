"""Selected image material and actual multimodal Local Vector indexing custody."""

import base64
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _output_artifact_event_payload,
    _record_output_artifact_graphs,
)
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.sources import canonical
from branespace.app.services.relevance.sources.message_images import read_message_image
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_artifacts import AgentRunArtifactDraft
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import resolved_target
from tests.integration.relevance.context.test_multimodal_embedding import image_material
from tests.integration.relevance.custody import test_selected_sources as selected_sources
from tests.integration.relevance.runtime.test_selected_planner import SelectedPlannerContract
from tests.integration.relevance.runtime.test_selected_retrieval import SelectedRetrievalContract
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract
from tests.integration.substrate.artifacts.test_contextual_turn_storage import (
    ContextualTurnContract,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.models import embedding_provider as embedding


class SelectedMessageImageContract:
    arrange = SelectedPlannerContract.arrange
    message = SelectedPlannerContract.message
    route = SelectedPlannerContract.route
    authorize = SelectedPlannerContract.authorize
    graph = staticmethod(ContextualTurnContract.graph)

    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            MessageVectorContract._native_statement(self, session, statement, values)

    def captured_storage(self):
        return RelevanceProjectionStorage(
            self.home,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
        )

    def read(self, change, *, storage=None, position=1):
        return read_message_image(
            app_home=self.home,
            source=change.source,
            position=position,
            storage=storage or self.captured_storage(),
        )

    def foreign_scope(self):
        return ConversationStorageContract.provision_scope(SimpleNamespace(provider=self.storage))

    def deny_before_object_read(self, change, **values):
        with (
            patch.object(LocalObjectStore, "get_bounded", side_effect=AssertionError("read bytes")),
            self.assertRaises(
                (
                    ResourceAuthorityError,
                    CoreStorageUnavailable,
                    ConversationStorageError,
                    ValueError,
                )
            ),
        ):
            self.read(change, **values)

    def prepare(self):
        # Only the synthetic model changes; source and Local Vector are the real
        # plugin packages, installed, activated and granted through their APIs.
        write_provider = embedding._write_provider_plugin

        def multimodal_provider(*args, **kwargs):
            manifest = write_provider(*args, **kwargs)
            runtime = manifest.parent / "runtime.py"
            for path in (manifest, runtime):
                source = path.read_text().replace(
                    embedding.MODEL_EMBED_CONTRACT_ID, MODEL_EMBED_MULTIMODAL_CONTRACT_ID
                )
                source = source.replace(
                    embedding.MODEL_EMBED_CONTRACT_DIGEST, MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST
                )
                if path == runtime:
                    start = source.index('"resolved_target": {')
                    end = source.index("\n            },", start) + len("\n            }")
                    source = (
                        source[:start]
                        + '"resolved_target": '
                        + repr(resolved_target(dimensions=4))
                        + source[end:]
                    )
                path.write_text(source)
            return manifest

        with patch.object(embedding, "_write_provider_plugin", multimodal_provider):
            SelectedPlannerContract.prepare(self)

    def generated_message(self, *, conversation=None, principal=None):
        raw = base64.b64decode(image_material()["data_base64_chunks"][0])
        image = self.objects.put(raw)
        text = PreparedMessageContent(message_content_bytes_from_text("A synthetic red image."))
        message = str(uuid4())
        with self.storage.session() as session, session.transaction() as scope:
            registry = self.graph(session)
            turn = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="core.conversation.turn", actor_id=None
            )
            (artifact,) = _record_output_artifact_graphs(
                registry=registry,
                scope=scope,
                turn_id=turn.id,
                drafts=(AgentRunArtifactDraft(1, "red.png", "image/png", raw),),
                stored_objects=(image,),
                actor_id=None,
                ownership=session.ownership,
                principal_scope=principal or self.principal,
            )
            event = session.events.append(
                event_type="kernel.conversation.turn.completed",
                source="kernel.conversation.runtime",
                actor_id=self.principal.principal_id,
                payload={
                    "conversation_id": conversation or self.focus,
                    "turn_id": turn.id,
                    "output_message_id": message,
                    "output_content_object_id": text.object_id.value,
                    "output_artifacts": [_output_artifact_event_payload(artifact)],
                },
            )
            session.branes.create_brane(
                brane_id=message, brane_type="core.message", source_event_id=event.id
            )
            session.structured_content.publish(
                brane_id=message,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                content=text.content,
                scope=scope,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            change = next(
                change
                for change in session.relevance_messages.list_changes(
                    after_revision=0,
                    through_revision=session.relevance_messages.current_revision()[0],
                    limit=256,
                )
                if change.source.message_id == message
            )
        return change, artifact, raw

    def finish(self, service, authorization):
        states = []
        for _ in range(24):
            attempt = service.run_once()
            state = str(attempt.state)
            states.append(state)
            self.assertNotIn(state, ("retry", "outcome_unknown"), attempt)
            if state == "idle":
                break
        else:
            self.fail("multimodal index worker did not settle")
        self.assertIn("promoted", states)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertIsNotNone(record)
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
            (started,) = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.multimodal.started",)
            )
            (completed,) = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.multimodal.completed",)
            )
            self.assertEqual(started.payload["invocation_id"], completed.payload["invocation_id"])
            self.assertNotIn("data_base64_chunks", repr((started.payload, completed.payload)))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_multimodal_worker_preserves_exact_space_for_text_material(self):
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)

    def test_multimodal_text_increment_inherits_and_answers_http_query(self):
        self.prepare()
        target = selected_sources.SelectedSourcesContract.conversation(self)
        self.message(target, text="Synthetic initial related message")
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        added, _ = self.message(target, text="Synthetic additional related message")
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        disclosed = []

        def observe(**values):
            disclosed.extend(values["text_inputs"])
            return invoke(**values)

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", observe):
            states = []
            for _ in range(24):
                attempt = service.run_once()
                state = str(attempt.state)
                states.append(state)
                self.assertNotIn(state, ("retry", "outcome_unknown"), attempt)
                if state == "idle":
                    break
            self.assertIn("promoted", states)
            self.assertEqual(states[-1], "idle")
        self.assertEqual(disclosed, ["Synthetic additional related message"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertIsNotNone(record.base_generation)
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
            vectors = session.message_vectors.read_page(job_id=record.job_id)
            self.assertEqual(len(vectors), 3)
            self.assertIn(added, [value.message_id for value in vectors])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called", "called"])
        SelectedRetrievalContract.bind_client(self)
        SelectedRetrievalContract.authorize_query(self)
        response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["results"], response.text)

    def test_real_multimodal_worker_indexes_generated_image_from_selected_storage(self):
        self.prepare()
        _, artifact, raw = self.generated_message()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        disclosed = []

        def observe(**values):
            disclosed.extend(values["material_inputs"])
            return invoke(**values)

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", observe):
            self.finish(service, authorization)
        (image,) = [item for item in disclosed if item["type"] == "raster_image"]
        self.assertEqual(image["sha256"], "sha256:" + artifact.content_object_id)
        self.assertEqual(base64.b64decode(image["data_base64_chunks"][0]), raw)
        self.assertEqual(len(disclosed), 3)

    def test_generated_image_facets_page_exactly_and_answer_http_query(self):
        self.prepare()
        target = selected_sources.SelectedSourcesContract.conversation(self)
        change, _, _ = self.generated_message(conversation=target)
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            rows, after = [], None
            while page := session.message_vectors.read_facet_page(
                job_id=record.job_id, after=after, limit=1
            ):
                rows.extend(page)
                after = page[-1].key
            self.assertEqual(len(rows), 3)
            self.assertEqual(len({row.key for row in rows}), 3)
            (image,) = [row for row in rows if row.image_facet is not None]
            self.assertEqual(image.message_id, change.source.message_id)
            self.assertEqual(image.content_object_id.value, change.source.content_object_id)
            self.assertFalse(image.lexical_terms)
            self.assertEqual(len(session.message_vectors.read_page(job_id=record.job_id)), 2)
        SelectedRetrievalContract.bind_client(self)
        SelectedRetrievalContract.authorize_query(self)
        claims = []
        require_material = canonical._require_message_claim_material

        def observe(owner, source, message, claim):
            require_material(owner, source, message, claim)
            claims.append(dict(claim))

        with patch.object(canonical, "_require_message_claim_material", observe):
            response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["results"], response.text)
        self.assertTrue(
            any(
                claim["evidence"]["evidence_type_id"] == "relevance.material.raster_image.v1"
                for claim in claims
            )
        )

    def indexed_related_image(self):
        self.prepare()
        target = selected_sources.SelectedSourcesContract.conversation(self)
        change, artifact, _ = self.generated_message(conversation=target)
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        SelectedRetrievalContract.bind_client(self)
        SelectedRetrievalContract.authorize_query(self)
        return change, artifact, authorization

    def test_raster_owner_loss_prevents_query_vector_release(self):
        _, artifact, _ = self.indexed_related_image()
        self.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
        )
        response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())

    def test_raster_owner_loss_after_ranking_prevents_claim_release(self):
        _, artifact, _ = self.indexed_related_image()
        owner = self.composition.query_service
        current = owner._response_is_current
        observed = []

        def revoke_after_ranking(*args, **values):
            claims = values["response"].payload["claims"]
            self.assertTrue(
                any(
                    claim["evidence"]["evidence_type_id"] == "relevance.material.raster_image.v1"
                    for claim in claims
                )
            )
            if not observed:
                self.edit_projection(
                    "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
                )
            observed.append(True)
            return current(*args, **values)

        with patch.object(owner, "_response_is_current", revoke_after_ranking):
            response = SelectedRetrievalContract.query(self)
        self.assertTrue(observed)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())

    def test_raster_proof_substitution_after_ranking_prevents_claim_release(self):
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        self.indexed_related_image()
        owner = self.composition.query_service
        current = owner._response_is_current
        observed = []

        def replace_material_proof(*args, **values):
            original = values["response"]
            self.assertTrue(current(*args, **values))
            payload = to_json_compatible(original.payload)
            image_claims = [
                claim
                for claim in payload["claims"]
                if claim["evidence"]["evidence_type_id"] == "relevance.material.raster_image.v1"
            ]
            self.assertTrue(image_claims)
            for claim in image_claims:
                claim["evidence"]["evidence_digest"] = "sha256:" + "0" * 64
            values["response"] = type(original).from_payload(payload)
            observed.append(True)
            return current(*args, **values)

        with patch.object(owner, "_response_is_current", replace_material_proof):
            response = SelectedRetrievalContract.query(self)
        self.assertTrue(observed)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())

    def test_raster_increment_inherits_exact_evidence_without_reembedding(self):
        change, _, authorization = self.indexed_related_image()
        service = self.composition.maintenance_runtime.service
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            old = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            initial = session.message_vectors.read_facet_page(job_id=old.job_id)
        added, _ = self.message(
            change.source.conversation_id, text="Only this text needs embedding."
        )
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        disclosed = []

        def observe(**values):
            disclosed.extend(values["text_inputs"])
            self.assertIsNone(values.get("material_inputs"))
            return invoke(**values)

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", observe):
            states = []
            for _ in range(24):
                attempt = service.run_once()
                states.append(str(attempt.state))
                self.assertNotIn(states[-1], ("retry", "outcome_unknown"), attempt)
                if states[-1] == "idle":
                    break
        self.assertIn("promoted", states)
        self.assertEqual(states[-1], "idle")
        self.assertEqual(disclosed, ["Only this text needs embedding."])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                old.maintenance_route_digest
            )
            self.assertEqual(record.base_generation.job_id, old.job_id)
            vectors = session.message_vectors.read_facet_page(job_id=record.job_id)
            self.assertEqual(len(vectors), 4)
            self.assertEqual(
                tuple(value for value in vectors if value.message_id != added), initial
            )
        response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["results"], response.text)

    def test_archived_image_is_fenced_and_all_its_facets_are_tombstoned(self):
        change, _, authorization = self.indexed_related_image()
        selected_sources.SelectedSourcesContract.mutate(
            self, change.source.conversation_id, "archive"
        )
        response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "unavailable")
        self.assertFalse(response.json()["results"])
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        with patch.object(
            worker_protocol,
            "_invoke_presealed_model_embedding",
            side_effect=AssertionError("reembedded archived image"),
        ):
            states = []
            for _ in range(24):
                attempt = service.run_once()
                states.append(str(attempt.state))
                self.assertNotIn(states[-1], ("retry", "outcome_unknown"), attempt)
                if states[-1] == "idle":
                    break
        self.assertIn("promoted", states)
        self.assertEqual(states[-1], "idle")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertEqual(session.message_vectors.count(job_id=record.job_id), 1)
            rows = session.message_vectors.read_facet_page(job_id=record.job_id)
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0].message_id, change.source.message_id)
        response = SelectedRetrievalContract.query(self)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["results"], response.text)

    def test_exact_image_read_retains_the_supplied_owner(self):
        self.arrange()
        change, artifact, raw = self.generated_message()
        storage = self.captured_storage()
        material, provenance = self.read(change, storage=storage)
        self.assertEqual(base64.b64decode(material["data_base64_chunks"][0]), raw)
        self.assertEqual(provenance["artifact_id"], artifact.artifact_id)
        self.assertEqual(provenance["artifact_version_id"], artifact.artifact_version_id)

    def test_grouped_message_authority_still_checks_live_image_after_text(self):
        from branespace.app.services.relevance.maintenance.materialization import (
            _materialize_message,
        )
        from branespace.app.services.relevance.persistence.vector_sources import (
            require_material_sources_current,
        )

        self.prepare()
        change, artifact, _ = self.generated_message()
        authorization = self.authorize()
        prepared = self.planner.complete_authorization_route(
            authorization=authorization,
            require_maintenance_authorization=lambda scope, **values: (
                SelectedPlannerContract.require_maintenance(self, scope, **values)
            ),
        )
        storage = self.captured_storage()
        items, tombstones, _ = _materialize_message(
            self.home, prepared, change, source_storage=storage
        )
        self.assertEqual(len(items), 2)
        self.assertIn("document_text", items[0])
        self.assertIn("document_material", items[1])
        arguments = dict(source=prepared.source, tombstones=tombstones)
        with storage.read() as selected:
            require_material_sources_current(items=items, storage=selected, **arguments)
            changed = dict(items[1])
            changed["document_material"] = {
                **changed["document_material"],
                "sha256": "sha256:" + "0" * 64,
            }
            with self.assertRaisesRegex(ValueError, "material changed"):
                require_material_sources_current(
                    items=(items[0], changed), storage=selected, **arguments
                )
        self.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
        )
        with storage.read() as selected, self.assertRaises(ResourceAuthorityError):
            require_material_sources_current(items=items, storage=selected, **arguments)
        self.assertFalse(self.call_log.exists())

    def test_foreign_artifact_in_owned_message_cannot_release_image_bytes(self):
        self.arrange()
        change, _, _ = self.generated_message(principal=self.foreign_scope())
        self.deny_before_object_read(change)

    def test_owned_artifact_in_foreign_conversation_cannot_release_image_bytes(self):
        self.arrange()
        foreign = selected_sources.SelectedSourcesContract.conversation(self, self.foreign_scope())
        change, _, _ = self.generated_message(conversation=foreign)
        self.deny_before_object_read(change)

    def test_missing_artifact_owner_cannot_release_image_bytes(self):
        self.arrange()
        change, artifact, _ = self.generated_message()
        self.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
        )
        self.deny_before_object_read(change)

    def test_unwitnessed_artifact_owner_cannot_release_image_bytes(self):
        self.arrange()
        change, artifact, _ = self.generated_message(principal=self.foreign_scope())
        self.edit_projection(
            "UPDATE resource_ownerships SET principal_id=?,private_space_id=? WHERE resource_id=?",
            (self.principal.principal_id, self.principal.private_space_id, artifact.artifact_id),
        )
        self.deny_before_object_read(change)

    def test_missing_generated_relation_cannot_release_image_bytes(self):
        self.arrange()
        change, _, _ = self.generated_message()
        self.edit_projection(
            "DELETE FROM relations WHERE relation_type=?",
            ("core.conversation.turn.generated_artifact_version",),
        )
        self.deny_before_object_read(change)

    def test_graph_repointed_to_later_canonical_fact_cannot_release_image_bytes(self):
        self.arrange()
        change, _, _ = self.generated_message()
        with self.storage.session() as session, session.transaction():
            (relation,) = session.relations.list_relations_for_target_by_types(
                target_type="brane",
                target_id=change.source.turn_id,
                relation_types=("core.conversation.turn.generated_artifact_version",),
                limit=2,
            )
            original = session.events.get_event(relation.source_event_id)
            late = session.events.append(
                event_type=original.event_type,
                source=original.source,
                actor_id=original.actor_id,
                payload=original.payload,
            )
        self.edit_projection(
            "UPDATE relations SET source_event_id=? WHERE id=?", (late.id, relation.id)
        )
        self.deny_before_object_read(change)

    def test_changed_source_or_invalid_slot_cannot_read_other_object_bytes(self):
        self.arrange()
        change, _, _ = self.generated_message()
        for source in (
            replace(change.source, content_object_id="0" * 64),
            replace(change.source, turn_id=str(uuid4())),
        ):
            with self.subTest(source=source):
                self.deny_before_object_read(replace(change, source=source))
        for position in (0, -1, 5, True):
            with self.subTest(position=position):
                self.deny_before_object_read(change, position=position)

    def test_archive_restore_changeback_does_not_revive_captured_image_source(self):
        self.arrange()
        change, _, _ = self.generated_message()
        selected_sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
        selected_sources.SelectedSourcesContract.mutate(self, self.focus, "restore")
        self.deny_before_object_read(change)

    def test_archive_during_object_read_discards_material(self):
        self.arrange()
        change, _, _ = self.generated_message()
        read = LocalObjectStore.get_bounded
        observed = []

        def archive(store, *args, **kwargs):
            result = read(store, *args, **kwargs)
            selected_sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
            observed.append(True)
            return result

        with patch.object(LocalObjectStore, "get_bounded", archive), self.assertRaises(ValueError):
            self.read(change)
        self.assertEqual(observed, [True])

    def test_retained_image_cannot_cross_history_generation(self):
        self.arrange()
        change, _, _ = self.generated_message()
        storage = self.captured_storage()
        history_id = str(uuid4())
        storage._history = replace(
            storage.history,
            history_id=history_id,
            identity=replace(storage.history.identity, history_id=history_id),
        )
        self.deny_before_object_read(change, storage=storage)

    def test_artifact_owner_loss_at_actual_embedding_boundary_prevents_model_call(self):
        self.prepare()
        _, artifact, _ = self.generated_message()
        self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        reached = []

        def remove_owner(**values):
            before = values["before_provider_dispatch"]

            def at_dispatch():
                self.edit_projection(
                    "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
                )
                reached.append(True)
                before()

            values["before_provider_dispatch"] = at_dispatch
            return invoke(**values)

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", remove_owner):
            for _ in range(12):
                attempt = service.run_once()
                if reached:
                    break
        self.assertEqual(reached, [True])
        self.assertNotEqual(str(attempt.state), "promoted")
        self.assertFalse(self.call_log.exists())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            (started,) = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.multimodal.started",)
            )
            (failed,) = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.multimodal.failed",)
            )
            self.assertEqual(started.payload["invocation_id"], failed.payload["invocation_id"])
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=("kernel.model.embedding.multimodal.completed",)
                ),
                (),
            )


class SQLiteSelectedMessageImageTests(SelectedMessageImageContract, unittest.TestCase):
    engine = "sqlite"
    setUp = selected_sources.SQLiteSelectedSourcesTests.setUp


class PostgreSQLSelectedMessageImageTests(SelectedMessageImageContract, PostgreSQLRestoreFixture):
    engine = "postgresql"

    def setUp(self):
        PostgreSQLRestoreFixture.setUp(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def test_native_history_enrollment_invalidates_captured_image_reader(self):
        self.arrange()
        change, _, _ = self.generated_message()
        storage = self.captured_storage()
        self.enroll()
        self.deny_before_object_read(change, storage=storage)
