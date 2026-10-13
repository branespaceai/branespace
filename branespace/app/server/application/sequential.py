"""Selected-store composition of the sequential HTTP command owner."""

from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata_classification import (
    SequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.agents.runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction.metadata_classification import (
    SequentialHttpResponseConstructionMetadataAdapter,
)
from branespace.app.services.agents.runs.sequential.http.construction.production_owner import (
    ProductionSequentialHttpResponseConstructionChallengeOwnerFactory,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    ProductionSequentialHttpConsumedRunExecutor,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    ProductionSequentialHttpChallengeOwnerFactory,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)


def compose_sequential_http_commands(
    *,
    app_home,
    source_roots,
    mounted_runtime,
    authority_scope,
    computer_execution_process_gates,
    web_shell_presenter_registry,
    trusted_shell_origin,
    model_input_capture=None,
):
    publication = mounted_runtime.loading_result._publication_metadata
    if publication is None or publication.storage_provider is None:
        raise ValueError("Sequential HTTP composition requires published storage custody.")
    conversation_storage, history = publication.storage_provider, publication.history
    sequential_http_metadata = SequentialHttpDurableMetadataAdapter(
        reader=SelectedSequentialInspectionReader(
            storage_provider=conversation_storage, expected_history=history
        ),
    )
    sequential_generated_artifact_handoff = SequentialGeneratedArtifactHandoff()
    sequential_http_executor = ProductionSequentialHttpConsumedRunExecutor(
        app_home=app_home,
        storage_provider=conversation_storage,
        expected_history=history,
        verified_authority_scope=authority_scope,
        computer_process_gates=computer_execution_process_gates,
        metadata_classifier=sequential_http_metadata,
        generated_artifact_handoff=sequential_generated_artifact_handoff,
        model_input_capture=model_input_capture,
    )
    sequential_http_owner_factory = ProductionSequentialHttpChallengeOwnerFactory(
        home=app_home,
        plugin_source_roots=tuple(Path(root) for root in source_roots),
        mounted_runtime=mounted_runtime,
        verified_authority_scope=authority_scope,
        consumed_run_executor=sequential_http_executor,
        presenter_registry=web_shell_presenter_registry,
        shell_origin=trusted_shell_origin,
    )
    sequential_http_response_construction_owner_factory = (
        ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
            home=app_home,
            plugin_source_roots=tuple(Path(root) for root in source_roots),
            mounted_runtime=mounted_runtime,
            verified_authority_scope=authority_scope,
            computer_process_gates=computer_execution_process_gates,
            metadata_classifier=sequential_http_metadata,
            presenter_registry=web_shell_presenter_registry,
            shell_origin=trusted_shell_origin,
            model_input_capture=model_input_capture,
        )
    )
    sequential_http_challenge_custody = SequentialHttpChallengeCustodyManager(
        owner_factory=sequential_http_owner_factory,
        response_construction_owner_factory=(sequential_http_response_construction_owner_factory),
        cancellation_preflight_reader=sequential_http_metadata,
    )
    sequential_http_commands = SequentialHttpAgentRunCommandCoordinator(
        custody_manager=sequential_http_challenge_custody,
        idempotency_coordinator=SequentialHttpIdempotencyCoordinator(
            storage_provider=conversation_storage
        ),
        metadata_classifier=sequential_http_metadata,
        start_preflight_reader=sequential_http_metadata,
        cancellation_preflight_reader=sequential_http_metadata,
    )
    response_commands = SequentialHttpResponseConstructionCommandCoordinator(
        custody_manager=sequential_http_challenge_custody,
        idempotency_coordinator=SequentialHttpIdempotencyCoordinator(
            storage_provider=conversation_storage
        ),
        metadata_reader=SequentialHttpResponseConstructionMetadataAdapter(
            reader=SelectedSequentialInspectionReader(
                storage_provider=conversation_storage, expected_history=history
            ),
        ),
    )
    return (
        sequential_http_challenge_custody,
        sequential_http_commands,
        sequential_generated_artifact_handoff,
        response_commands,
    )
