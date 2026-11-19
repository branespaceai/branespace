"""Compose exact consumer custody, compactor policy and independent summary effects."""

from dataclasses import asdict, replace

from branespace.app.services.governance.capabilities.invocations.handler_selection import (
    selected_provider_handler,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError

from .cache import reusable_context
from .journal import ContextJournal
from .measurement import ModelMeasurementSession
from .preparation import NativeRequestBudget, prepare_context_request
from .provider import BoundCompactionProvider
from .summary import BoundSummaryModel, summary_request


def prepare_conversation_request(
    *,
    layout,
    home,
    roots,
    runtime,
    request,
    model_scope,
    require_model_current,
    read_model_context_current=None,
    read_model_context_dispatch=None,
    activity_sink=None,
    vault=None,
    retain_sources=None,
    usage_scope=None,
):
    owner = layout.owner
    if request is None:
        raise ContextBudgetError("model invocation authority unavailable")

    def current(context_request):
        # One model boundary may return the requested Context facts with its
        # own acquisition. Otherwise the Context owner acquires them after this
        # callback. Neither path exposes storage custody to model/plugin code.
        if context_request is not None and read_model_context_current is not None:
            return read_model_context_current(context_request)
        reason = require_model_current()
        if reason is not None:
            raise ContextBudgetError("model authority changed")
        return None

    def dispatch_current():
        return compactor.require_current(read_model_current=read_model_context_dispatch)

    compactor = BoundCompactionProvider(
        home=home,
        roots=roots,
        runtime=runtime,
        storage_provider=owner.storage_provider,
        caller_plugin_id=request.caller_plugin_id,
        command_origin=request.command_origin,
        read_model_current=current,
        context_owner=owner,
        vault=vault,
    )
    record = compactor.profile_record
    document = record.document
    mode = getattr(document, "context_strategy", "compact")
    if retain_sources is not None:
        # Retention is itself a separately granted effect. Model admission does
        # not authorize it, and no source is saved before exact compactor admission.
        retained = retain_sources(compactor.require_in_session)
        layout = replace(layout, units=(*layout.units, *retained))
    activation = next(
        (
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == request.selected_provider_plugin_id
        ),
        None,
    )
    if activation is None:
        raise ContextBudgetError("model release unavailable")
    measurement = ModelMeasurementSession(
        home=home,
        roots=roots,
        storage_provider=owner.storage_provider,
        handler=selected_provider_handler(runtime.provider_handlers, request_envelope=request),
        envelope=request,
        authority_scope=model_scope,
        require_current=compactor.require_current,
        require_dispatch_current=dispatch_current,
        dispatch_model_guard=require_model_current,
        release_revision=activation.runtime_artifact_revision,
        vault=vault,
        streaming=activity_sink is not None,
        discovery=(None if runtime._publication_metadata is None else
                   runtime._publication_metadata.model_fact_discovery()),
    )
    # Discover the exact model constraints with protected input first. Avoid
    # disclosing the original full history merely to rediscover known limits.
    model_budget = NativeRequestBudget(measurement, layout.render(()))
    units, summary_sources = reusable_context(
            owner,
            layout.units,
            target=model_budget.target,
            compactor=compactor,
            profile_revision=record.revision,
            inspect_cache=mode == "compact",
        )
    journal = ContextJournal.begin(
        storage_provider=owner.storage_provider,
        principal=owner.principal,
        conversation_id=owner.conversation_id,
        actor_id=request.caller_plugin_id,
        require_authority=compactor.require_in_session,
        model_target=model_budget.target,
        compaction_provider_id=document.compaction_provider_id,
        profile_revision=record.revision,
        **owner.journal_parent,
        process_generation=owner.generation_id,
        compaction_revision=compactor.configuration_revision,
    )

    def summary_factory():
        summary = BoundSummaryModel(
            home=home,
            roots=roots,
            runtime=runtime,
            storage_provider=owner.storage_provider,
            compactor_plugin_id=document.compaction_provider_plugin_id,
            model_provider_id=request.selected_provider_id,
            model_plugin_id=request.selected_provider_plugin_id,
            model_id=owner.model_id,
            command_origin=request.command_origin,
            require_current=compactor.require_current,
            vault=vault,
            usage_scope=usage_scope,
        )
        summary.journal = journal
        return NativeRequestBudget(summary.measurement, summary.initial_payload), summary.invoke

    def progress(value):
        if owner.progress_sink is not None:
            owner.progress_sink(
                "context_compaction",
                {key: item for key, item in asdict(value).items() if item is not None},
            )

    result = prepare_context_request(
        units=units,
        render=layout.render,
        measurement_render=lambda units: layout.render(units, refresh=False),
        model_budget=model_budget,
        summary_budget=None,
        summary_factory=summary_factory if mode == "compact" else None,
        summary_request=lambda units, instructions, output: summary_request(
            owner.model_id,
            units,
            instructions,
            output,
        ),
        invoke_summary=None,
        invoke_compactor=compactor.invoke,
        journal=journal,
        plugin_settings=compactor.settings,
        require_current=compactor.require_current,
        validate_source=owner.validate_source,
        require_authority=compactor.require_in_session,
        mode=mode,
        recent_token_limit=getattr(document, "recent_context_tokens", None),
        progress_sink=progress,
        summary_sources=summary_sources,
        requested_output_tokens=request.payload.get("generation", {}).get("max_output_tokens"),
    )
    return result, journal, measurement.validate_connection
