"""Content-free lineage guards; native SQL is covered by selected-store tests."""

import unittest
from types import SimpleNamespace
from uuid import uuid4

from branespace.data_layer.common.relevance.vectors.artifact_values import (
    digest,
    inherited_scope_coordinates,
    scope_coordinates,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError


class ArtifactScopeTests(unittest.TestCase):
    def setUp(self):
        self.route, self.space = ("sha256:" + character * 64 for character in "ab")
        self.scope = {
            "scope_digest": digest(["projection.artifact.scope.v1", self.route, self.space]),
            "maintenance_route_digest": self.route,
            "projection_space_digest": self.space,
        }
        self.base = {
            "job_id": str(uuid4()),
            "scope_digest": self.scope["scope_digest"],
            "epoch": 2,
            "published_epoch": 2,
            "retired": 0,
        }
        self.parent = SimpleNamespace(
            maintenance_route_digest="sha256:" + "c" * 64,
            base_generation=SimpleNamespace(
                job_id=self.base["job_id"],
                generation=2,
                maintenance_route_digest="sha256:" + "d" * 64,
                projection_space_digest=self.space,
            ),
            authorization=SimpleNamespace(
                target_generation=SimpleNamespace(generation=3, projection_space_digest=self.space)
            ),
        )

    def test_handoff_keeps_original_scope_even_when_immediate_base_route_also_changed(self):
        self.assertEqual(
            inherited_scope_coordinates(self.parent, self.base, self.scope),
            (self.scope["scope_digest"], self.route, self.space),
        )
        self.assertNotEqual(scope_coordinates(self.parent)[0], self.scope["scope_digest"])

    def test_missing_or_unpublished_exact_base_cannot_fall_back_to_current_route(self):
        for changes in (
            {"job_id": str(uuid4())},
            {"epoch": 1},
            {"published_epoch": None},
            {"published_epoch": 1},
            {"retired": 1},
            {"scope_digest": "sha256:" + "e" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ProjectionGenerationError):
                inherited_scope_coordinates(self.parent, self.base | changes, self.scope)
        for base, scope in ((None, self.scope), (self.base, None)):
            with (
                self.subTest(base_missing=base is None),
                self.assertRaises(ProjectionGenerationError),
            ):
                inherited_scope_coordinates(self.parent, base, scope)

    def test_scope_identity_and_semantic_space_remain_exact(self):
        for key in self.scope:
            with self.subTest(key=key), self.assertRaises(ProjectionGenerationError):
                inherited_scope_coordinates(
                    self.parent, self.base, self.scope | {key: "sha256:" + "e" * 64}
                )
        self.parent.authorization.target_generation.projection_space_digest = "sha256:" + "e" * 64
        with self.assertRaises(ProjectionGenerationError):
            inherited_scope_coordinates(self.parent, self.base, self.scope)

    def test_successor_must_advance_its_exact_base(self):
        for generation in (1, 2):
            self.parent.authorization.target_generation.generation = generation
            with self.subTest(generation=generation), self.assertRaises(ProjectionGenerationError):
                inherited_scope_coordinates(self.parent, self.base, self.scope)
