# Initial classifier configuration for routing plugins

Status: owner-approved implementation design, 2026-10-15. This document is not
architecture authority. ADR-171 owns routing; ADR-097 and ADR-127 own explicit
composition/default selection, and ADR-064 keeps manifest discovery inert.

## User outcome

Installing a routing plugin should not leave a hidden, empty classifier field.
Setup should save a valid plugin-authored classifier default, or otherwise the
instance's explicitly selected default inference model, as the initial classifier.
The Modules settings form shows the saved choice and permits changing it.
Routing and model permissions retain their ordinary review before use.

## Approved bounded rule

- Host-owned setup recognizes the `profile.route` contract, never a concrete
  plugin id, provider brand or model name. It initializes only a router with
  exactly one **required** `model.infer` selector and no stored settings.
  Optional classifiers and deterministic routers are left alone.
- Valid plugin-authored schema defaults take precedence over the instance
  default. An authored classifier that is incomplete, invalid or unavailable
  requires explicit setup; it must not be silently replaced by another model.
  In the absence of an authored classifier, the source is the exact current,
  active **Basic Inference default** selected by the user or onboarding.
  Its provider and model must pass ordinary model
  option/contract validation. Setup does not choose the first installed model,
  the cheapest provider, a cloud service, or a target by name.
- Initialization composes the existing settings replacement command with an
  expected absent revision. Other required settings must be satisfied by the
  plugin's declared defaults; otherwise setup shows what still needs choosing.
  Existing settings, including an intentionally empty saved document, are never
  overwritten. A concurrent settings edit wins over initialization.
- Initialization belongs to explicit installation/activation and model
  onboarding. Bounded startup reconciliation may finish this same missing
  initial configuration after the selected runtime is ready. Discovery,
  listings, Profile inspection and message dispatch remain read-only with
  respect to settings.
- A later change to the instance default does not alter a router, its saved
  Profiles, their captured revisions, or a running operation. There is no
  runtime default substitution. A user may change the saved classifier through
  ordinary module settings and review/save affected routing Profiles.
- With no usable explicit default, setup presents an inline model choice and
  does not call the plugin ready for routing. It never sends a test inference
  to find a working model and never invents a grant.
- A successful activation remains distinguishable from incomplete settings
  setup. Unknown writes are read back, never blindly retried. Router/classifier
  permissions, recipient disclosure, exact candidates and uncertain dispatch
  handling remain under ADR-171.

## Architecture and alternatives

This is a bounded amendment to ADR-171's initial-configuration rule and the
related default-use clarification in ADR-127/097. It creates no new numbered
ADR, generic dependency injector, default-provider registry, schema annotation,
model inference path or permission shortcut. The existing model selector remains
inert data; the trusted setup owner, not the plugin manifest, supplies the write
authority and selected value.

Requiring manual configuration leaves the reported first-use gap. A hardcoded
classifier would impose a provider/account and become stale. Resolving the
current chat model during each message would silently change recipient and
revision semantics. Saving one exact initial choice avoids both problems.

## Focused R&D checks

Exercise authored classifier precedence, a fresh activated router with a
configured default, install before
model onboarding, a deliberately changed classifier, no default, an unavailable
model, optional/ambiguous selectors, incomplete non-model settings, concurrent
settings/default edits and uncertain persistence. Confirm no provider inference,
grant, candidate rewrite, held-prompt replay or fallback occurs during setup.
Then verify the saved value and ordinary Profile permission review in the Shell.
This work does not qualify a release or regenerate package artifacts.

## R&D implementation and evidence, 2026-10-15

`app/services/agents/routing/setup.py` composes existing settings preparation,
runtime admission and transactional persistence. Ready-runtime startup and model
onboarding call it. Ordinary activation retains its normal supervised restart;
setup completes against that new mounted generation. The implementation never
loads providers from an inspection or message-dispatch path.

Nineteen disposable integration tests exercise defaults and precedence, a renamed
independent router, required nested selectors, absent model options, incompatible
structured inference, exact provider identity, concurrent default/settings/runtime
changes, one settings event, and uncertain acknowledgements. They assert no model
inference. The focused checks run were:

```console
.venv/bin/python -m unittest tests.integration.agents.routing.test_setup tests.integration.agents.routing.test_inspection tests.unit.app.services.onboarding.test_commands tests.unit.app.services.onboarding.test_runtime_reconciliation
.venv/bin/python -m unittest tests.integration.onboarding.test_first_run_runtime_expansion
.venv/bin/python -m unittest tests.integration.onboarding.test_sequential_preset_startup_reconciliation tests.architecture.conversations.test_accepted_profile_routing_adr tests.architecture.repository.test_accepted_runtime_contract_adrs tests.architecture.application.test_app_service_package_layout
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries
```

The first command passed 64 tests; the real loopback onboarding command passed
6 tests after enabling its disposable local HTTP listeners outside the sandbox.
The remaining focused checks passed. The plugin's 22 synthetic tests and Ruff
passed. The changed routing/onboarding/test directories meet the 15-entry and
1,000-line limits. Test discovery identities were refreshed without running the
exhaustive product suite.

The broader repository architecture check still reports eight existing structure
violations outside this change: five overfull directories and three oversized
source files. These were not waived or reorganized as part of router setup.
The package-layout inventory was corrected to reflect the existing three-file
Registry acquisition owner and the new routing setup module. This evidence is
focused R&D, not release qualification or live model-quality validation.

The owner's existing Oracle-backed development home then exercised the real
startup path. After an idle-state check, normal storage maintenance completed
with zero forward migrations, the updated router was activated, and the
development supervisor restarted. Startup saved the previously absent classifier
as the already selected Basic Inference default, OpenAI `gpt-6.1-sol`. A normal
settings read and the Shell's routing editor agreed on the saved value. The Shell
reconnected, and the existing routing Profile was saved against the new settings
revision while preserving its destinations and fallback.

The ordinary review exposed the router and classifier permissions separately.
The OpenAI destination already had model/context access; the local Ollama
destination still required conversation-context access. No grants were added,
model calls made, or held prompts replayed during this check. The failed prompt
and paused queue remained inspectable. This demonstrates live setup and review,
not permission completion or a successful routed conversation. Private UI
observations are retained under
`/private/tmp/branespace-chat-recovery-20261015/`.

The owner subsequently approved the two outstanding scopes explicitly. The
ordinary Shell review granted the router and OpenAI `gpt-6.1-sol` classifier
access, then granted the local Ollama `gemma4:latest` destination bounded text
conversation access. A refreshed review showed routing access allowed and both
destinations allowed at their last review. The queue still showed the failed
prompt as held, with a paused queue and one existing exchange. No prompt was
submitted or replayed and no model call was made. This completes the permissions
setup check; it does not establish routing quality or a successful live turn.
