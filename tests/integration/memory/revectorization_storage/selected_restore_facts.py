"""Synthetic Memory facts shared by native archives and stopped SQLite snapshots."""

import struct
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.ports.memory.corpus import MemoryForgetAction, MemoryObservationIdentity
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract


class MemoryRestoreFacts:
    facts = MemoryCorpusContract.facts

    def publish(self, provider, facts, *, expected_pin=None):
        owner, observation, generation, items = facts
        with provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            store.reserve(
                owner=owner,
                observation=observation,
                expected_generation_pin=expected_pin,
                scope=scope,
            )
            return store.retain(
                owner=owner,
                observation=observation,
                expected_generation_pin=expected_pin,
                generation=generation,
                items=items,
                scope=scope,
            )

    def call(self, provider, method, owner, **kwargs):
        with provider.session() as session, session.transaction() as scope:
            return getattr(session.memory_corpus, method)(owner=owner, scope=scope, **kwargs)

    def batch(self, provider, owner, state, *, limit=8):
        page = self.call(provider, "read_rebuild_page", owner, expected=state, limit=limit)
        dimensions = state.target.vector_space.dimensions
        # Both sign bits and every float32 byte must survive native recovery.
        raw = struct.pack("<" + str(dimensions) + "f", 1.0, -0.0, *([0.0] * (dimensions - 2)))
        return self.call(
            provider,
            "commit_rebuild_page",
            owner,
            expected=state,
            page=page,
            vectors=tuple(raw for _ in page),
        )

    def seed(self, provider):
        cases = []
        for state, dimensions in (
            ("promoted", 1536),
            ("ready", 4),
            ("building", 8192),
            ("abandoned", 4),
        ):
            facts = self.facts(count=3)
            owner, observation, source, items = facts
            items = (
                replace(items[0], proposition="Synthetic forgotten 🧠"),
                replace(items[1], proposition="Synthetic retained Žluťoučký"),
                items[2],
            )
            facts = (owner, observation, source, items)
            self.publish(provider, facts)
            action = MemoryForgetAction(str(uuid4()), items[0].memory_id, 1)
            self.call(provider, "record_forget", owner, action=action, outcome="forgotten")
            pending = MemoryObservationIdentity(str(uuid4()), "sha256:" + "b" * 64, str(uuid4()))
            declined = MemoryObservationIdentity(str(uuid4()), "sha256:" + "c" * 64, str(uuid4()))
            self.call(
                provider,
                "reserve",
                owner,
                observation=pending,
                expected_generation_pin=source.generation_pin,
            )
            self.call(
                provider,
                "reserve",
                owner,
                observation=declined,
                expected_generation_pin=source.generation_pin,
            )
            self.call(
                provider,
                "decline",
                owner,
                observation=declined,
                expected_generation_pin=source.generation_pin,
            )
            target = self.facts(dimensions=dimensions)[2]
            with provider.session() as session, session.transaction() as scope:
                runtime = RuntimeService(
                    runtime=session.runtime,
                    events=session.events,
                    transactions=session.transactions,
                )
                job = runtime.create_job_in_current_transaction(
                    scope=scope, job_type="memory.revectorize.v1", payload={}, actor_id=None
                )
                runtime.transition_job_in_current_transaction(
                    scope=scope, job_id=job.id, state="running", actor_id=None
                )
                rebuild = session.memory_corpus.begin_rebuild(
                    owner=owner,
                    job_id=job.id,
                    source_generation_pin=source.generation_pin,
                    target=target,
                    scope=scope,
                )
            rebuild = self.batch(provider, owner, rebuild, limit=1)
            if state in {"promoted", "ready"}:
                rebuild = self.batch(provider, owner, rebuild)
                rebuild = self.call(provider, "ready_rebuild", owner, expected=rebuild)
            if state == "promoted":
                rebuild = self.call(provider, "promote_rebuild", owner, job_id=job.id)
            elif state == "abandoned":
                rebuild = self.call(
                    provider,
                    "abandon_rebuild",
                    owner,
                    job_id=job.id,
                    source_generation_pin=source.generation_pin,
                )
            # Retain an unsettled host Job even for a private terminal receipt:
            # recovery must not infer host settlement from the corpus state.
            self.assertEqual(rebuild.state, state)
            cases.append((facts, action, pending, declined, rebuild))
        return tuple(cases)

    def read_facts(self, provider, cases):
        captured = []
        with provider.session() as session, session.read_snapshot():
            store = session.memory_corpus
            for facts, action, pending, declined, rebuild in cases:
                owner, observation, _, _ = facts
                snapshot = store.snapshot(owner=owner)
                receipts = tuple(
                    store.read_receipt(owner=owner, observation_id=value.observation_id)
                    for value in (observation, pending, declined)
                )
                page = store.read_page(
                    owner=owner,
                    generation_pin=snapshot.generation.generation_pin,
                    high_water_sequence=snapshot.high_water_sequence,
                    exclude_causal_id="different",
                )
                self.assertEqual(len(page), 2)
                self.assertNotIn(action.memory_id, {item.item.memory_id for item in page})
                captured.append(
                    (
                        snapshot,
                        receipts,
                        page,
                        store.read_rebuild(owner=owner, job_id=rebuild.job_id),
                        store.query_items(plugin_id=owner.plugin_id),
                        session.runtime.get_job(rebuild.job_id),
                    )
                )
        for facts, action, _, _, _ in cases:
            state = self.call(provider, "forget_state", facts[0], action=action)
            self.assertEqual(state.replayed_outcome, "forgotten")
            captured.append(state)
        return tuple(captured)

    def advance_after_backup(self, provider, cases):
        # Real, admissible mutations make it impossible for a no-op restore to pass.
        for facts, _, _, _, rebuild in cases:
            owner, _, source, _ = facts
            if rebuild.state == "promoted":
                self.publish(
                    provider,
                    self.facts(
                        owner=owner,
                        generation=rebuild.target,
                        dimensions=rebuild.target.vector_space.dimensions,
                        count=1,
                    ),
                    expected_pin=rebuild.target.generation_pin,
                )
            elif rebuild.state == "ready":
                self.call(provider, "promote_rebuild", owner, job_id=rebuild.job_id)
            elif rebuild.state == "building":
                self.batch(provider, owner, rebuild)
            else:
                self.publish(
                    provider,
                    self.facts(owner=owner, generation=source, count=1),
                    expected_pin=source.generation_pin,
                )

    def resume_restored_build(self, provider, cases):
        facts, _, _, _, rebuild = next(case for case in cases if case[-1].state == "building")
        page = self.call(provider, "read_rebuild_page", facts[0], expected=rebuild)
        self.assertEqual(len(page), 1)  # The committed batch was retained exactly.
        current = self.batch(provider, facts[0], rebuild)
        current = self.call(provider, "ready_rebuild", facts[0], expected=current)
        self.assertEqual(current.state, "ready")
        current = self.call(provider, "promote_rebuild", facts[0], job_id=current.job_id)
        self.assertEqual(current.state, "promoted")
