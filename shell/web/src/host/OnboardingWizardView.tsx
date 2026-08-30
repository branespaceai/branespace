import { For, Show, type Accessor, type JSX } from "solid-js";

import type { ModelOption } from "../contracts/agentic";
import type {
  OnboardingProviderStatus,
  OnboardingSnapshot,
} from "../contracts/onboarding";
import type { PluginRegistryOperations } from "../contracts/pluginRegistry";
import { RegistryManager } from "./RegistryManager";
import { UiLoadingIndicator, UiTooltip } from "./UiPrimitives";

export type DiscoveryRole = "inference" | "embedding";
export type OnboardingStepIndex = 0 | 1 | 2 | 3;

export interface OnboardingActivity {
  readonly kind:
    | "applying_onboarding"
    | "discovering_models"
    | "inspecting_onboarding"
    | "preparing_provider";
  readonly label: string;
}

export interface EmbeddingSelectionOption extends ModelOption {
  readonly vectorSpaceDigest: string | null;
  readonly dimensions: number | null;
}

interface ProviderStepViewModel {
  readonly providerKey: Accessor<string>;
  readonly provider: Accessor<OnboardingProviderStatus | undefined>;
  readonly apiKey: Accessor<string>;
  readonly organizationId: Accessor<string>;
  readonly baseUrl: Accessor<string>;
  readonly modelId: Accessor<string>;
  readonly chooseProvider: (providerKey: string) => void;
  readonly setApiKey: (value: string) => void;
  readonly setOrganizationId: (value: string) => void;
  readonly setBaseUrl: (value: string) => void;
  readonly setModelId: (value: string) => void;
}

export interface OnboardingWizardViewModel {
  readonly snapshot: Accessor<OnboardingSnapshot | undefined>;
  readonly operationsAvailable: Accessor<boolean>;
  readonly registryOperations: PluginRegistryOperations | undefined;
  readonly expanded: Accessor<boolean>;
  readonly activeStep: Accessor<OnboardingStepIndex>;
  readonly furthestStep: Accessor<OnboardingStepIndex>;
  readonly busy: Accessor<boolean>;
  readonly registryStepReady: Accessor<boolean>;
  readonly missingSource: Accessor<readonly { readonly pluginId: string }[]>;
  readonly error: Accessor<string | undefined>;
  readonly progress: Accessor<string | undefined>;
  readonly activity: Accessor<OnboardingActivity | undefined>;
  readonly inference: ProviderStepViewModel & {
    readonly modelOptions: Accessor<readonly ModelOption[]>;
  };
  readonly embedding: ProviderStepViewModel & {
    readonly modelOptions: Accessor<readonly EmbeddingSelectionOption[]>;
  };
  readonly setRegistryReady: (ready: boolean) => void;
  readonly setLocalSourcesOnly: (enabled: boolean) => void;
  readonly close: () => void;
  readonly goToStep: (step: OnboardingStepIndex) => void;
  readonly goBack: () => void;
  readonly goNext: () => void;
  readonly stepIssue: (step: OnboardingStepIndex) => string | undefined;
  readonly discoveryButtonDisabled: (
    role: DiscoveryRole,
    provider: OnboardingProviderStatus,
  ) => boolean;
  readonly discoveryButtonLabel: (
    role: DiscoveryRole,
    provider: OnboardingProviderStatus,
  ) => string;
  readonly configureAndDiscover: (role: DiscoveryRole) => Promise<void>;
  readonly finish: () => Promise<void>;
}

interface OnboardingWizardViewProps {
  readonly model: OnboardingWizardViewModel;
  readonly dialogRef: (element: HTMLDialogElement) => void;
}

const ONBOARDING_STEPS = [
  {
    label: "Plugin source",
    shortLabel: "Registry",
    description: "Choose where Branespace discovers trusted plugin metadata.",
  },
  {
    label: "Inference",
    shortLabel: "Inference",
    description: "Connect the model provider used for Agent responses.",
  },
  {
    label: "Embeddings",
    shortLabel: "Embeddings",
    description: "Choose an independent provider for semantic indexing.",
  },
  {
    label: "Review & finish",
    shortLabel: "Review",
    description: "Review the exact defaults before Core applies the plan.",
  },
] as const;

export function OnboardingWizardView(props: OnboardingWizardViewProps) {
  const model = props.model;
  return (
    <dialog
      class="onboarding"
      classList={{
        "onboarding--configured": model.snapshot()?.state === "configured",
      }}
      aria-labelledby="onboarding-title"
      aria-describedby="onboarding-description"
      aria-modal="true"
      hidden={!model.expanded()}
      ref={props.dialogRef}
      onCancel={(event) => {
        event.preventDefault();
        model.close();
      }}
      onClose={() => {
        if (model.expanded()) model.close();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) model.close();
      }}
    >
      <div class="onboarding__shell">
        <header class="onboarding__header">
          <div>
            <p class="system-eyebrow">Branespace setup</p>
            <h2 id="onboarding-title">Onboarding Wizard</h2>
            <p id="onboarding-description">
              Connect your plugin source and choose independent model defaults.
            </p>
          </div>
          <button
            class="onboarding__close"
            type="button"
            disabled={model.busy()}
            onClick={model.close}
          >
            Close
          </button>
        </header>

        <div class="onboarding__layout">
          <WizardProgress model={model} />
          <div
            class="onboarding__viewport"
            aria-busy={model.activity() !== undefined}
          >
            <Show when={model.activity()}>
              {(activity) => (
                <UiLoadingIndicator
                  class="onboarding__activity"
                  label={activity().label}
                  variant="linear"
                />
              )}
            </Show>
            <Show when={!model.operationsAvailable()}>
              <p class="system-callout system-callout--error" role="alert">
                Trusted command authority is required to run onboarding.
              </p>
            </Show>
            <Show
              when={
                model.snapshot()?.state === "configured" &&
                model.snapshot()?.readinessState !== "ready"
              }
            >
              <p class="system-callout system-callout--warning" role="alert">
                {onboardingReadinessMessage(model.snapshot()!)}
              </p>
            </Show>
            <RegistryStep model={model} />
            <Show when={model.registryStepReady() && model.snapshot()}>
              {(snapshot) => (
                <>
                  <InferenceStep model={model} snapshot={snapshot()} />
                  <EmbeddingStep model={model} snapshot={snapshot()} />
                  <ReviewStep model={model} snapshot={snapshot()} />
                </>
              )}
            </Show>
            <Show when={model.missingSource().length > 0}>
              <p class="system-callout system-callout--warning">
                Missing plugin source:{" "}
                {model.missingSource().map((plugin) => plugin.pluginId).join(", ")}.
              </p>
            </Show>
            <Show when={model.error()}>
              {(text) => (
                <p class="system-callout system-callout--error" role="alert">
                  {text()}
                </p>
              )}
            </Show>
            <Show when={model.progress()}>
              {(text) => (
                <p class="system-callout" aria-live="polite">
                  {text()}
                </p>
              )}
            </Show>
          </div>
        </div>
        <WizardFooter model={model} />
      </div>
    </dialog>
  );
}

function onboardingReadinessMessage(snapshot: OnboardingSnapshot): string {
  if (snapshot.readinessState === "indeterminate") {
    return "Setup is saved, but Core cannot currently verify the required plugin lifecycle and runtime state.";
  }
  if (
    snapshot.readinessBlockers.some(
      (blocker) => blocker.code === "activation_runtime_artifact_drift",
    )
  ) {
    return "Setup is saved, but a required plugin changed under an already activated release version. Publish and activate a new plugin release, or restore the exact activated bytes; restarting or reauthorizing cannot repair this.";
  }
  return "Setup is saved, but one or more required plugin runtimes need repair before Branespace is ready.";
}

function WizardProgress(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <nav class="onboarding__progress" aria-label="Onboarding progress">
      <p class="onboarding__progress-label">Setup progress</p>
      <ol>
        <For each={ONBOARDING_STEPS}>
          {(step, index) => {
            const stepIndex = () => index() as OnboardingStepIndex;
            const complete = () => model.stepIssue(stepIndex()) === undefined;
            return (
              <li>
                <button
                  class="onboarding__step"
                  classList={{
                    "is-current": model.activeStep() === stepIndex(),
                    "is-complete": complete(),
                  }}
                  type="button"
                  aria-current={
                    model.activeStep() === stepIndex() ? "step" : undefined
                  }
                  disabled={
                    model.busy() || stepIndex() > model.furthestStep()
                  }
                  onClick={() => model.goToStep(stepIndex())}
                >
                  <span class="onboarding__step-index" aria-hidden="true">
                    {complete() ? "✓" : index() + 1}
                  </span>
                  <span class="onboarding__step-copy">
                    <strong>{step.label}</strong>
                    <small>{step.description}</small>
                  </span>
                </button>
              </li>
            );
          }}
        </For>
      </ol>
      <div class="onboarding__trust-note">
        <span aria-hidden="true">⌂</span>
        <p>
          Core validates every change. Credentials remain secret references and
          are never stored in this browser view.
        </p>
      </div>
    </nav>
  );
}

function RegistryStep(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <section
      class="onboarding__panel"
      role="tabpanel"
      aria-labelledby="onboarding-step-registry"
      hidden={model.activeStep() !== 0}
    >
      <StepHeading
        id="onboarding-step-registry"
        step="Step 1 of 4"
        title="Choose a plugin source"
        description="Use the official registry, connect a private registry, or explicitly continue with local source roots only."
      />
      <Show when={model.expanded()}>
        <RegistryManager
          operations={model.registryOperations}
          context="onboarding"
          onEnabledStateChange={model.setRegistryReady}
          onLocalOnlyChange={model.setLocalSourcesOnly}
        />
      </Show>
      <Show when={!model.registryStepReady()}>
        <p class="system-callout system-callout--warning">
          Add or enable at least one checked registry, or choose the local-source
          path before continuing.
        </p>
      </Show>
    </section>
  );
}

function InferenceStep(props: {
  model: OnboardingWizardViewModel;
  snapshot: OnboardingSnapshot;
}) {
  const model = props.model;
  const selection = model.inference;
  return (
    <section
      class="onboarding__panel"
      role="tabpanel"
      aria-labelledby="onboarding-step-inference"
      hidden={model.activeStep() !== 1}
    >
      <StepHeading
        id="onboarding-step-inference"
        step="Step 2 of 4"
        title="Choose inference"
        description="Select the provider and exact model Branespace should use for Agent responses."
        note="Initial default only — add or switch providers later in Branespace Settings, and choose a different profile or model for any run."
      />
      <ProviderChoices
        legend="Inference provider"
        name="provider"
        providers={props.snapshot.providers}
        selectedKey={selection.providerKey()}
        role="inference"
        busy={model.busy()}
        onChoose={selection.chooseProvider}
      />
      <Show when={selection.provider()}>
        {(provider) => (
          <div class="onboarding__configuration">
            <ConfigurationHeading
              provider={provider()}
              localLabel="Local runtime"
              cloudLabel="Cloud connection"
            />
            <div class="onboarding__fields">
              <Show when={provider().requiredSecretNames.includes("api_key")}>
                <label>
                  <span>Inference API key</span>
                  <small>
                    {provider().defaultConnectionAvailable
                      ? "Existing default can be reused"
                      : "Required for this provider"}
                  </small>
                  <input
                    type="password"
                    autocomplete="off"
                    value={selection.apiKey()}
                    onInput={(event) =>
                      selection.setApiKey(event.currentTarget.value)
                    }
                  />
                </label>
              </Show>
              <Show when={provider().providerKey === "openai"}>
                <label>
                  <span>Organization ID</span>
                  <small>Optional</small>
                  <input
                    value={selection.organizationId()}
                    onInput={(event) =>
                      selection.setOrganizationId(event.currentTarget.value)
                    }
                  />
                </label>
              </Show>
              <Show when={provider().providerKey === "ollama"}>
                <label>
                  <span>Ollama base URL</span>
                  <small>Local endpoint</small>
                  <input
                    placeholder={provider().suggestedBaseUrl ?? undefined}
                    value={selection.baseUrl()}
                    onInput={(event) =>
                      selection.setBaseUrl(event.currentTarget.value)
                    }
                  />
                </label>
                <p class="onboarding__field-note">
                  Suggested local endpoint. Saving verifies it and loads
                  available models.{" "}
                  {props.snapshot.ollamaCliAvailable ? (
                    "Ollama is installed. Keep its service running and install at least one inference model."
                  ) : (
                    <>
                      <a
                        href={props.snapshot.ollamaDownloadUrl}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Download Ollama
                      </a>
                      , start it, and install an inference model.
                    </>
                  )}
                </p>
              </Show>
              <ModelField
                label="Inference model ID"
                help="Exact provider model"
                value={selection.modelId()}
                options={selection.modelOptions()}
                optionLabel={inferenceOptionLabel}
                onChange={selection.setModelId}
                action={
                  <DiscoveryButton
                    model={model}
                    role="inference"
                    provider={provider()}
                  />
                }
              />
            </div>
          </div>
        )}
      </Show>
    </section>
  );
}

function EmbeddingStep(props: {
  model: OnboardingWizardViewModel;
  snapshot: OnboardingSnapshot;
}) {
  const model = props.model;
  const selection = model.embedding;
  return (
    <section
      class="onboarding__panel"
      role="tabpanel"
      aria-labelledby="onboarding-step-embedding"
      hidden={model.activeStep() !== 2}
    >
      <StepHeading
        id="onboarding-step-embedding"
        step="Step 3 of 4"
        title="Choose embeddings"
        description="Use the same provider or keep semantic indexing local with an independent embedding model."
      />
      <ProviderChoices
        legend="Embedding provider"
        name="embedding-provider"
        providers={props.snapshot.providers}
        selectedKey={selection.providerKey()}
        role="embedding"
        busy={model.busy()}
        onChoose={selection.chooseProvider}
      />
      <Show when={selection.provider()}>
        {(provider) => (
          <div class="onboarding__configuration">
            <ConfigurationHeading
              provider={provider()}
              localLabel="Local embeddings"
              cloudLabel="Cloud embeddings"
            />
            <div class="onboarding__fields">
              <Show
                when={
                  provider().requiredSecretNames.includes("api_key") &&
                  provider().providerKey !== model.inference.providerKey()
                }
              >
                <label>
                  <span>Embedding API key</span>
                  <small>
                    {provider().defaultConnectionAvailable
                      ? "Existing default can be reused"
                      : "Required for this provider"}
                  </small>
                  <input
                    type="password"
                    autocomplete="off"
                    value={selection.apiKey()}
                    onInput={(event) =>
                      selection.setApiKey(event.currentTarget.value)
                    }
                  />
                </label>
              </Show>
              <Show
                when={
                  provider().providerKey === "openai" &&
                  provider().providerKey !== model.inference.providerKey()
                }
              >
                <label>
                  <span>Organization ID</span>
                  <small>Optional</small>
                  <input
                    value={selection.organizationId()}
                    onInput={(event) =>
                      selection.setOrganizationId(event.currentTarget.value)
                    }
                  />
                </label>
              </Show>
              <Show
                when={
                  provider().providerKey === "ollama" &&
                  provider().providerKey !== model.inference.providerKey()
                }
              >
                <label>
                  <span>Embedding Ollama base URL</span>
                  <small>Local endpoint</small>
                  <input
                    placeholder={provider().suggestedBaseUrl ?? undefined}
                    value={selection.baseUrl()}
                    onInput={(event) =>
                      selection.setBaseUrl(event.currentTarget.value)
                    }
                  />
                </label>
              </Show>
              <Show when={provider().providerKey === "ollama"}>
                <p class="onboarding__field-note">
                  {props.snapshot.ollamaCliAvailable ? (
                    "Only installed Ollama models that advertise embedding capability are eligible."
                  ) : (
                    <>
                      <a
                        href={props.snapshot.ollamaDownloadUrl}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Download Ollama
                      </a>
                      , start it, and install an embedding model.
                    </>
                  )}
                </p>
              </Show>
              <ModelField
                label="Embedding model ID"
                help="Exact vector model"
                value={selection.modelId()}
                options={selection.modelOptions()}
                optionLabel={embeddingOptionLabel}
                onChange={selection.setModelId}
                action={
                  <DiscoveryButton
                    model={model}
                    role="embedding"
                    provider={provider()}
                  />
                }
              />
            </div>
            <Show
              when={
                selection
                  .modelOptions()
                  .find((option) => option.modelId === selection.modelId())
                  ?.vectorSpaceDigest
              }
            >
              {(digest) => (
                <p class="onboarding__vector-space">
                  Vector space <code>{digest()}</code>
                </p>
              )}
            </Show>
          </div>
        )}
      </Show>
    </section>
  );
}

function ReviewStep(props: {
  model: OnboardingWizardViewModel;
  snapshot: OnboardingSnapshot;
}) {
  const model = props.model;
  return (
    <section
      class="onboarding__panel"
      role="tabpanel"
      aria-labelledby="onboarding-step-review"
      hidden={model.activeStep() !== 3}
    >
      <StepHeading
        id="onboarding-step-review"
        step="Step 4 of 4"
        title="Review your setup"
        description="Core will validate, install, configure, and compile these exact defaults."
      />
      <div class="onboarding__review-grid">
        <ReviewCard
          eyebrow="Inference"
          title={model.inference.provider()?.label ?? "Not selected"}
          model={model.inference.modelId() || "No model selected"}
          local={model.inference.provider()?.kind === "local"}
        />
        <ReviewCard
          eyebrow="Embeddings"
          title={model.embedding.provider()?.label ?? "Not selected"}
          model={model.embedding.modelId() || "No model selected"}
          local={model.embedding.provider()?.kind === "local"}
        />
      </div>
      <section
        class="onboarding__foundation-summary"
        aria-labelledby="onboarding-foundations-title"
      >
        <div>
          <span>Core components</span>
          <strong id="onboarding-foundations-title">
            Foundation readiness
          </strong>
        </div>
        <div class="onboarding__checklist">
          <For each={props.snapshot.foundations}>
            {(plugin) => (
              <SetupStatus
                label={plugin.label}
                readinessRequirement={plugin.readinessRequirement}
                activated={plugin.activated}
                runtimeLoaded={plugin.runtimeLoaded}
                discovered={plugin.sourceDiscovered}
              />
            )}
          </For>
        </div>
      </section>
      <div class="onboarding__review-note">
        <span aria-hidden="true">i</span>
        <p>
          Cloud providers receive the request data sent to them. Local providers
          keep that model path on this host. Setup creates defaults; it does not
          silently grant model-run authorization.
        </p>
      </div>
    </section>
  );
}

function WizardFooter(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <footer class="onboarding__footer">
      <span>
        Step {model.activeStep() + 1} of {ONBOARDING_STEPS.length}
        <small>{ONBOARDING_STEPS[model.activeStep()].shortLabel}</small>
      </span>
      <div>
        <button
          class="shell-button"
          type="button"
          disabled={model.busy() || model.activeStep() === 0}
          onClick={model.goBack}
        >
          Back
        </button>
        <Show
          when={model.activeStep() === 3}
          fallback={
            <button
              class="shell-button shell-button--primary"
              type="button"
              disabled={model.busy()}
              onClick={model.goNext}
            >
              Next:{" "}
              {
                ONBOARDING_STEPS[
                  (model.activeStep() + 1) as OnboardingStepIndex
                ].shortLabel
              }
            </button>
          }
        >
          <button
            class="shell-button shell-button--primary"
            type="button"
            disabled={model.busy() || model.stepIssue(3) !== undefined}
            onClick={() => void model.finish()}
          >
            {model.busy() ? "Applying…" : "Finish setup"}
          </button>
        </Show>
      </div>
    </footer>
  );
}

function StepHeading(props: {
  id: string;
  step: string;
  title: string;
  description: string;
  note?: string;
}) {
  return (
    <header class="onboarding__panel-heading">
      <p>{props.step}</p>
      <h3 id={props.id}>{props.title}</h3>
      <span>{props.description}</span>
      <Show when={props.note}>
        {(note) => (
          <span class="onboarding__choice-note" role="note">
            <span aria-hidden="true">↔</span>
            {note()}
          </span>
        )}
      </Show>
    </header>
  );
}

function ProviderChoices(props: {
  legend: string;
  name: string;
  providers: readonly OnboardingProviderStatus[];
  selectedKey: string;
  role: DiscoveryRole;
  busy: boolean;
  onChoose(providerKey: string): void;
}) {
  return (
    <fieldset class="onboarding__providers" disabled={props.busy}>
      <legend>{props.legend}</legend>
      <For each={props.providers}>
        {(provider) => {
          const supported = () =>
            provider.supportState === "supported" &&
            (props.role === "inference" || provider.embeddingProviderId !== null);
          const summary = () => {
            if (!supported()) {
              return props.role === "embedding"
                ? "No shipped embedding runtime"
                : "Runtime not shipped";
            }
            if (provider.kind === "local") {
              return props.role === "embedding"
                ? "Local embeddings"
                : "Local runtime";
            }
            return props.role === "embedding" ? "Cloud embeddings" : "Cloud API";
          };
          return (
            <label
              class="onboarding__provider"
              classList={{
                "is-disabled": !supported(),
                "is-selected": props.selectedKey === provider.providerKey,
              }}
            >
              <input
                type="radio"
                name={props.name}
                value={provider.providerKey}
                checked={props.selectedKey === provider.providerKey}
                disabled={!supported()}
                onChange={() => props.onChoose(provider.providerKey)}
              />
              <span class="onboarding__provider-mark" aria-hidden="true">
                {provider.label.slice(0, 2).toUpperCase()}
              </span>
              <span class="onboarding__provider-copy">
                <strong>{provider.label}</strong>
                <small>{summary()}</small>
              </span>
              <span class="onboarding__provider-check" aria-hidden="true">
                ✓
              </span>
            </label>
          );
        }}
      </For>
    </fieldset>
  );
}

function ConfigurationHeading(props: {
  provider: OnboardingProviderStatus;
  localLabel: string;
  cloudLabel: string;
}) {
  return (
    <div class="onboarding__configuration-title">
      <div>
        <span>
          {props.provider.kind === "local" ? props.localLabel : props.cloudLabel}
        </span>
        <strong>{props.provider.label}</strong>
      </div>
      <ConnectionState provider={props.provider} />
    </div>
  );
}

function ConnectionState(props: { provider: OnboardingProviderStatus }) {
  return (
    <span
      class="onboarding__connection-state"
      classList={{ "is-ready": props.provider.defaultConnectionAvailable }}
    >
      <span aria-hidden="true" />
      {props.provider.defaultConnectionAvailable ? "Connected" : "Setup needed"}
    </span>
  );
}

function ModelField<T extends ModelOption>(props: {
  label: string;
  help: string;
  value: string;
  options: readonly T[];
  optionLabel: (option: T) => string;
  onChange: (value: string) => void;
  action?: JSX.Element;
}) {
  return (
    <div class="onboarding__model-field">
      <label>
        <span>{props.label}</span>
        <small>{props.help}</small>
        <Show
          when={props.options.length > 0}
          fallback={
            <input
              value={props.value}
              onInput={(event) => props.onChange(event.currentTarget.value)}
            />
          }
        >
          <select
            value={props.value}
            onChange={(event) => props.onChange(event.currentTarget.value)}
          >
            <For each={props.options}>
              {(option) => (
                <option
                  value={option.modelId}
                  disabled={!isSelectableModel(option)}
                >
                  {props.optionLabel(option)}
                </option>
              )}
            </For>
          </select>
        </Show>
      </label>
      <Show when={props.action}>
        {(action) => <span class="onboarding__model-action">{action()}</span>}
      </Show>
    </div>
  );
}

function DiscoveryButton(props: {
  model: OnboardingWizardViewModel;
  role: DiscoveryRole;
  provider: OnboardingProviderStatus;
}) {
  const label = () =>
    props.model.discoveryButtonLabel(props.role, props.provider);
  const disabled = () =>
    props.model.discoveryButtonDisabled(props.role, props.provider);
  return (
    <UiTooltip label={label()}>
      {(descriptionId) => (
        <button
          class="onboarding__discovery"
          type="button"
          aria-label={label()}
          aria-describedby={descriptionId}
          aria-disabled={disabled()}
          onClick={() => {
            if (!disabled()) {
              void props.model.configureAndDiscover(props.role);
            }
          }}
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M15.6 6.8A6 6 0 1 0 16 12" />
            <path d="M15.7 2.9v4.4h-4.4" />
          </svg>
        </button>
      )}
    </UiTooltip>
  );
}

function ReviewCard(props: {
  eyebrow: string;
  title: string;
  model: string;
  local: boolean | undefined;
}) {
  return (
    <article class="onboarding__review-card">
      <div class="onboarding__review-icon" aria-hidden="true">
        {props.eyebrow === "Inference" ? "AI" : "⌁"}
      </div>
      <div>
        <span>{props.eyebrow}</span>
        <h4>{props.title}</h4>
        <code>{props.model}</code>
      </div>
      <span
        class="onboarding__review-path"
        classList={{ "is-local": props.local === true }}
      >
        {props.local === undefined
          ? "Incomplete"
          : props.local
            ? "Local path"
            : "Cloud egress"}
      </span>
    </article>
  );
}

function SetupStatus(props: {
  label: string;
  readinessRequirement: "source" | "runtime";
  activated: boolean;
  runtimeLoaded: boolean;
  discovered: boolean;
}) {
  const state = (): "missing" | "planned" | "ready" => {
    if (!props.discovered) return "missing";
    if (props.readinessRequirement === "source" || props.runtimeLoaded) {
      return "ready";
    }
    return "planned";
  };
  const detail = () => {
    if (!props.discovered) return "source missing";
    if (props.readinessRequirement === "source") return "source ready";
    if (props.runtimeLoaded) return "runtime ready";
    return props.activated ? "will load when you finish" : "included in setup";
  };
  return (
    <span class={`onboarding__status is-${state()}`}>
      {props.label}: {detail()}
    </span>
  );
}

export function isSelectableModel(option: ModelOption): boolean {
  return (
    option.availability === "available" ||
    option.availability === "recommended" ||
    option.availability === "adapter_supported" ||
    option.availability === "adapter_supported_unconfirmed"
  );
}

function inferenceOptionLabel(option: ModelOption): string {
  if (option.availability === "recommended") {
    return `${option.modelId} · recommended`;
  }
  if (option.availability === "adapter_supported") {
    return `${option.modelId} · supported by adapter`;
  }
  if (option.availability === "account_available") {
    return `${option.modelId} · compatibility unconfirmed`;
  }
  if (option.availability === "adapter_supported_unconfirmed") {
    return `${option.modelId} · supported by adapter · account availability unconfirmed`;
  }
  if (option.availability === "saved_unavailable") {
    return `${option.modelId} · saved model unavailable`;
  }
  return option.availability === "available"
    ? option.modelId
    : `${option.modelId} · unavailable`;
}

function embeddingOptionLabel(option: EmbeddingSelectionOption): string {
  if (option.dimensions === null) {
    return `${option.modelId} · saved model unavailable`;
  }
  return `${option.modelId} · ${option.dimensions}d`;
}
