from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocations import (
    invoke_capability_provider,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME

GENERIC_MODEL_EMBED_UNSUPPORTED_REASON = (
    "model.embed is not available through generic capability invocation."
)


class ModelEmbeddingGenericExclusionTests(unittest.TestCase):
    def test_invalid_origin_wins_before_generic_embedding_rejection(self) -> None:
        result = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            command_origin="plugin.runtime",
            payload=object(),
            provider_id=" padded provider ",
        )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIn("not allowed from origin plugin.runtime", result.invocation_reason)
        self.assertNotEqual(
            result.invocation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )


if __name__ == "__main__":
    unittest.main()
