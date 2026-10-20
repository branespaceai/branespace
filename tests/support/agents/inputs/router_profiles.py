"""Saved router relational custody, integrity and rollback through native sessions."""

from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands


class RouterProfileContract:
    def test_saved_router_all_families_unicode_and_historical_reopen(self):
        _, _, command, agent = self.contextual_queue_fixture()
        _, _, _, profile = self.router_queue_fixture()
        basic = RoutingProfileCandidate(
            "basic",
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            command["submission"]["preset_id"],
            command["submission"]["preset_revision"],
            "",
        )
        workspace = RoutingProfileCandidate(
            "workspace",
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
            agent.preset_id,
            agent.revision,
            "🧠" * 1024,
        )
        changed = self.replace_router(
            profile,
            replace(
                profile.document,
                display_name="Router 🌦️",
                router_settings_revision="settings:one",
                candidates=(basic, *profile.document.candidates, workspace),
                fallback_alias="workspace",
            ),
        )
        changed_again = self.replace_router(changed, replace(changed.document, fallback_alias=None))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.routing_profiles
            self.assertEqual(store.get(profile.profile_id), changed_again)
            for old in (profile, changed):
                event, _ = store.event_for_revision(old.profile_id, old.revision)
                self.assertEqual(store.record_at_event(event), old)
            root = store._fields._root(profile.profile_id)
            self.assertNotIn("record_json", root)
            self.assertEqual(len(store._fields._candidates(profile.profile_id)), 4)

    def test_saved_router_foreign_keys_order_and_fallback_are_enforced(self):
        _, _, _, profile = self.router_queue_fixture()
        cases = (
            ("routing_profiles", "source_event_id", "absent-event"),
            ("routing_profile_candidates", "sequential_revision", "rev_" + "f" * 32),
            ("routing_profile_candidates", "alias", "repeated"),
            ("routing_profile_fallbacks", "alias", "absent"),
            ("routing_profile_fallbacks", "profile_id", None),
        )
        for table, column, value in cases:
            with (
                self.subTest(column=column),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_update(session, table, column, value, "profile_id", profile.profile_id)
        for value in (0, 33):
            with self.subTest(position=value), self.provider.session() as session:
                errors = (
                    self.constraint_error,
                    getattr(self, "check_constraint_error", self.constraint_error),
                )
                with self.assertRaises(errors), session.transaction():
                    self.native_update(
                        session,
                        "routing_profile_candidates",
                        "position",
                        value,
                        "profile_id",
                        profile.profile_id,
                    )
        with self.provider.session() as session:
            candidate = profile.document.candidates[0]
            with self.assertRaises(self.constraint_error), session.transaction():
                self.native_delete(
                    session,
                    "captured_sequential_profile_revisions",
                    "revision",
                    candidate.preset_revision,
                )

    def test_saved_router_corruption_fails_and_exact_rebuild_repairs(self):
        _, _, _, profile = self.router_queue_fixture()
        with self.provider.session() as session, session.transaction():
            self.native_update(
                session,
                "routing_profile_candidates",
                "description",
                "Wrong description",
                "profile_id",
                profile.profile_id,
            )
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises((ObjectStoreIntegrityError, ValueError)),
        ):
            session.routing_profiles.get(profile.profile_id)
        with self.provider.session() as session, session.transaction():
            session.routing_profiles.save(profile)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_profiles.get(profile.profile_id), profile)

    def test_saved_router_invalid_destination_and_partial_replace_roll_back(self):
        _, _, _, profile = self.router_queue_fixture()
        invalid = replace(profile.document.candidates[1], preset_revision="rev_" + "f" * 32)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.replace_router(
                profile,
                replace(profile.document, candidates=(profile.document.candidates[0], invalid)),
            )
        with self.provider.session() as session:
            store = session.routing_profiles
            before = session.events.list_events()
            execute = store._fields._models._execute

            def fail(statement, values):
                if statement.startswith("INSERT INTO routing_profile_fallbacks"):
                    raise RuntimeError("synthetic incomplete router replacement")
                return execute(statement, values)

            with (
                patch.object(store._fields._models, "_execute", fail),
                self.assertRaisesRegex(RuntimeError, "synthetic incomplete"),
            ):
                RoutingProfileCommands(
                    profiles=store, events=session.events, transactions=session
                ).mutate(
                    operation="replace",
                    profile_id=profile.profile_id,
                    document=replace(profile.document, display_name="Replacement"),
                    expected_revision=profile.revision,
                    timestamp=profile.updated_at,
                    command_origin="local.cli",
                    actor_id=None,
                )
            self.assertEqual(store.get(profile.profile_id), profile)
            self.assertEqual(session.events.list_events(), before)

    def test_saved_router_rejects_incomplete_event_witness_and_missing_candidates(self):
        _, _, _, profile = self.router_queue_fixture()
        with self.provider.session() as session:
            with self.assertRaises(ObjectStoreIntegrityError), session.transaction():
                event = session.events.append(
                    event_type="kernel.profile.routing_preset.created",
                    source="kernel.profile.routing_presets",
                    actor_id=None,
                    payload={"record": profile.payload},
                )
                self.native_update(
                    session,
                    "routing_profiles",
                    "source_event_id",
                    event.id,
                    "profile_id",
                    profile.profile_id,
                )
                session.routing_profiles.get(profile.profile_id)
            with self.assertRaises(ObjectStoreIntegrityError), session.transaction():
                self.native_delete(
                    session, "routing_profile_candidates", "profile_id", profile.profile_id
                )
                session.routing_profiles.get(profile.profile_id)
            self.assertEqual(session.routing_profiles.get(profile.profile_id), profile)

    def test_saved_router_delete_retains_destinations_without_permission_events(self):
        _, _, _, profile = self.router_queue_fixture()
        with self.provider.session() as session:
            store = session.routing_profiles
            before = {event.id for event in session.events.list_events()}
            result = RoutingProfileCommands(
                profiles=store, events=session.events, transactions=session
            ).mutate(
                operation="delete",
                profile_id=profile.profile_id,
                document=None,
                expected_revision=profile.revision,
                timestamp=profile.updated_at,
                command_origin="local.cli",
                actor_id=None,
            )
            self.assertEqual(store.get(profile.profile_id), result.record)
            self.assertNotIn(
                profile.profile_id, {r.profile_id for r in store.list_records(limit=101)}
            )
            self.assertEqual(len(store._fields._candidates(profile.profile_id)), 2)
            events = [event for event in session.events.list_events() if event.id not in before]
            self.assertEqual(
                [event.event_type for event in events], ["kernel.profile.routing_preset.deleted"]
            )
