from __future__ import annotations

import unittest

from branespace.app.services.models.embedding_presets import (
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    assert_preset_help,
    assert_preset_lifecycle,
)


class CliModelEmbeddingTargetPresetTests(LocalCliTestCase):
    def test_cli_exposes_family_specific_embedding_target_commands(self) -> None:
        assert_preset_lifecycle(
            self,
            "model-embedding",
            display_name="Local embeddings",
            create=document_args(),
            replace=document_args(
                display_name="Updated", embedding_model_id="pplx-embed-context-v1-4B"
            ),
            list_presets=list_model_embedding_target_presets,
            get_preset=get_model_embedding_target_preset,
            matches_event=lambda event: event.event_type.startswith(
                "kernel.model.embedding_target_preset."
            ),
        )

    def test_cli_help_names_the_independent_embedding_target_family(self) -> None:
        assert_preset_help(self, "model-embedding")

    def test_cli_never_echoes_a_rejected_secret_shaped_argument(self) -> None:
        sentinel = "sk-private-sentinel-value"
        code, stdout, stderr = self.run_cli(
            [
                "model-embedding",
                "presets",
                "create",
                *document_args(),
                "--api-key",
                sentinel,
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertNotIn(sentinel, stderr)
        self.assertIn("unrecognized arguments for sensitive command", stderr)


def document_args(
    *,
    display_name: str = "Local embeddings",
    embedding_model_id: str = "nomic-embed-text",
) -> list[str]:
    return [
        "--display-name",
        display_name,
        "--embedding-provider-id",
        "ai.branespace.provider.ollama.embedding",
        "--embedding-provider-plugin-id",
        "ai.branespace.provider.ollama",
        "--embedding-model-id",
        embedding_model_id,
    ]


if __name__ == "__main__":
    unittest.main()
