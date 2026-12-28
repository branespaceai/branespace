from __future__ import annotations

import inspect

from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)


class _MemoryOperationDependencyCases:
    def test_dependency_constructors_accept_no_raw_child_digests_or_semantic_state(self) -> None:
        forbidden = {
            "authority_scope_digest",
            "binding_digest",
            "content",
            "content_hash",
            "deadline",
            "idempotency_key",
            "input",
            "invocation_id",
            "prompt",
            "query_embedding_digest",
            "text",
        }
        callables = (
            MemoryRetentionInferenceDependency,
            MemoryQueryEmbeddingDependency,
            MemoryDocumentEmbeddingDependency,
            MemoryDependencyProfile.for_observe,
            MemoryDependencyProfile.for_recall,
        )
        for constructor in callables:
            with self.subTest(constructor=constructor):
                self.assertEqual(
                    set(inspect.signature(constructor).parameters) & forbidden,
                    set(),
                )
