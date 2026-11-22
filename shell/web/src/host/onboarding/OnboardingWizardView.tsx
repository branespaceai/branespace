import type { RuntimeSetupOperations } from "../../contracts/onboarding/runtimeSetup";
import { Accordion, Button, DialogWindow, Icon, SegmentedControl } from "@brane-uikit";
import { For, Show, createEffect, createSignal, type Accessor } from "solid-js";
import type { ManagedContextOperations } from "../../contracts/onboarding/managedContexts";
import { SystemManagedWorkspacesPanel } from "../system/managed/SystemManagedWorkspacesPanel";

import type {
  OnboardingProviderStatus,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import type { RelevanceAuthorizationFocus, RelevanceAuthorizationOperations } from "../../contracts/relevance/relevanceAuthorizations";
import { authorityGrantLabel } from "../../modules/agentic/profiles/presentation";
import { SystemRelevancePermissionsPanel } from "../permissions/SystemRelevancePermissionsPanel";
import { egressLabel } from "../permissions/RelevancePermissionPresentation";
import type { OnboardingProfileAuthorization } from "./onboardingHelpers";
import { SetupStatus } from "./OnboardingStatus";
import { RegistryManager } from "../system/plugins/registries/RegistryManager";
import type { RegistryContinueAction } from "../system/plugins/registries/registryManagerController";
import { InfoIcon } from "../system/plugins/registries/RegistryPresentation";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../ui/UiPrimitives";
import { ProviderSetupTable } from "./ProviderSetupTable";
import type { ProviderRole, ProviderSelection } from "./providerSelection";
import { MissingPluginSources, OnboardingPluginRepairActions } from "./OnboardingNotices";

export type DiscoveryRole = ProviderRole;
export type OnboardingStepIndex = 0 | 1 | 2 | 3 | 4;

export interface OnboardingActivity {
  readonly kind:
    | "applying_onboarding"
    | "discovering_models"
    | "inspecting_onboarding"
    | "preparing_provider";
  readonly label: string;
  readonly role?: ProviderRole;
  readonly providerKey?: string;
}

export interface OnboardingWizardViewModel {
  readonly snapshot: Accessor<OnboardingSnapshot | undefined>;
  readonly operationsAvailable: Accessor<boolean>;
  readonly runtimeSetup?: RuntimeSetupOperations;
  readonly prepareOllamaSetup: () => Promise<void>;
  readonly useOllamaModels: (inferenceModel: string, embeddingModel: string) => void;
  readonly registryOperations: PluginRegistryOperations | undefined;
  readonly expanded: Accessor<boolean>;
  readonly activeStep: Accessor<OnboardingStepIndex>;
  readonly busy: Accessor<boolean>;
  readonly registryStepReady: Accessor<boolean>;
  readonly missingSource: Accessor<readonly { readonly pluginId: string; readonly label: string }[]>;
  readonly registryAction: Accessor<RegistryContinueAction | undefined>;
  readonly setRegistryAction: (action: RegistryContinueAction | undefined) => void;
  readonly refreshSources: () => Promise<void>;
  readonly error: Accessor<string | undefined>;
  readonly repairPluginIds: Accessor<readonly string[]>;
  readonly pluginRepairAvailable: Accessor<boolean>;
  readonly openPluginRepair: (pluginId: string) => void;
  readonly progress: Accessor<string | undefined>;
  readonly activity: Accessor<OnboardingActivity | undefined>;
  readonly inference: ProviderSelection;
  readonly embedding: ProviderSelection;
  readonly setRegistryReady: (ready: boolean) => void;
  readonly setLocalSourcesOnly: (enabled: boolean) => void;
  readonly close: () => void;
  readonly closeRequested: Accessor<boolean>;
  readonly cancelClose: () => void;
  readonly confirmClose: () => void;
  readonly goBack: () => void;
  readonly goNext: () => void;
  readonly stepIssue: (step: OnboardingStepIndex) => string | undefined;
  readonly discoveryButtonDisabled: (
    role: DiscoveryRole,
    provider: OnboardingProviderStatus,
  ) => boolean;
  readonly configureAndDiscover: (role: DiscoveryRole, providerKey: string) => Promise<void>;
  readonly finish: () => Promise<void>;
  readonly complete: () => Promise<void>;
  readonly reviewPermissions: () => void;
  readonly profileAuthorization: OnboardingProfileAuthorization;
  readonly permissionsReady: Accessor<boolean>;
  readonly relevanceAuthorizations: Accessor<RelevanceAuthorizationOperations | undefined>;
  readonly relevanceFocus: Accessor<RelevanceAuthorizationFocus | undefined>;
  readonly moduleName?: (pluginId: string) => string | undefined;
  readonly onRelevanceReadinessChanged: (state: { ready: boolean; busy: boolean }) => void;
  readonly onAuthorizationChanged: () => void;
}

interface OnboardingWizardViewProps {
  readonly model: OnboardingWizardViewModel;
  readonly managedContexts?: ManagedContextOperations;
}

const ONBOARDING_STEPS = ["Registry", "Inference", "Embeddings", "Review", "Permissions"] as const;

export function OnboardingWizardView(props: OnboardingWizardViewProps) {
  const model = props.model;
  const [managed, setManaged] = createSignal(false);
  createEffect(() => { if (!model.expanded()) setManaged(false); });
  return (
    <DialogWindow class="onboarding" open={model.expanded()} size="wide" fill
      title="branespace.ai setup - onboarding Wizard" titleId="onboarding-title"
      closeLabel="Close" closeDisabled={model.busy()} dismissOnOutside={false} onClose={model.close}
      initialFocus={() => document.getElementById("onboarding-title") ?? undefined}
      titleAccessory={<UiTooltip material="glass" label="Set up Branespace in five steps: choose where to discover plugins, connect a provider and model for Agent responses, choose a separate provider and model for semantic search, review and save your defaults, then explicitly authorize their permissions. Next checks your chosen registry and lets you confirm its identity before it is saved. The Branespace app includes the starter plugins; choosing a registry does not install additional plugins. You can change model defaults later in Settings.">
        {id => <Button variant="quiet" class="br-icon-button" aria-label="About onboarding" aria-describedby={id}><InfoIcon /></Button>}
      </UiTooltip>}
      footer={
        <div class="onboarding__footer-stack">
          <Show when={model.error()}>
            {(text) => (
              <UiAlert severity="error" title="Setup could not continue" class="onboarding__notice"
                actions={<OnboardingPluginRepairActions model={model} />}>
                {text()}
              </UiAlert>
            )}
          </Show>
          <Show when={model.progress()}>
            {(text) => (
              <UiAlert severity="info" role="status" class="onboarding__notice">
                {text()}
              </UiAlert>
            )}
          </Show>
          <Show
            when={
              !model.error() && !model.progress() &&
              model.snapshot()?.state === "configured" &&
              model.snapshot()?.readinessState !== "ready"
            }
          >
            <UiAlert severity="warning" class="onboarding__notice" title="Setup needs attention"
              actions={<OnboardingPluginRepairActions model={model} />}>
              {onboardingReadinessMessage(model.snapshot()!)}
            </UiAlert>
          </Show>
          <Show when={!managed()} fallback={<div class="onboarding__footer">
            <span>Managed workspace<small>Optional connection</small></span>
            <div><Button variant="secondary" onClick={() => setManaged(false)}>Continue personal Core setup</Button></div>
          </div>}><WizardFooter model={model} /></Show>
        </div>
      }>
      <Show when={model.expanded()}>
        <div class="onboarding__layout">
          <div
            class="onboarding__viewport"
            aria-busy={model.activity() !== undefined}
          >
            <Show when={model.activity()?.providerKey === undefined && model.activity()?.kind !== "applying_onboarding" && model.activity()}>
              {(activity) => (
                <UiLoadingIndicator
                  class="onboarding__activity"
                  label={activity().label}
                  variant="linear"
                />
              )}
            </Show>
            <Show when={!model.operationsAvailable()}>
              <UiAlert severity="error" class="onboarding__notice">
                Trusted command authority is required to run onboarding.
              </UiAlert>
            </Show>
            <Show when={model.activeStep() === 0}>
              <section class="onboarding__workspace-choice" aria-label="Workspace setup choice">
                <h3>Choose your workspace</h3>
                <SegmentedControl class="br-segmented" aria-label="Workspace setup" value={managed() ? "managed" : "personal"}
                  onChange={value => setManaged(value === "managed")}>
                  <SegmentedControl.Item class="br-segmented__item" value="personal">
                    <SegmentedControl.ItemInput aria-label="Personal" /><SegmentedControl.ItemLabel class="br-segmented__label">Personal</SegmentedControl.ItemLabel>
                  </SegmentedControl.Item>
                  <SegmentedControl.Item class="br-segmented__item" value="managed" disabled={!props.managedContexts}>
                    <SegmentedControl.ItemInput aria-label="Join managed workspace" /><SegmentedControl.ItemLabel class="br-segmented__label">Join managed workspace</SegmentedControl.ItemLabel>
                  </SegmentedControl.Item>
                  <SegmentedControl.Indicator class="br-segmented__indicator" />
                </SegmentedControl>
                <Show when={!managed()}><p class="br-caption">Personal uses this Core’s selected database. No braneID account is needed.</p></Show>
              </section>
              <Show when={managed()}>
                <SystemManagedWorkspacesPanel operations={props.managedContexts} active={model.expanded() && managed()} cancelOnDispose />
              </Show>
            </Show>
            <Show when={!managed()}>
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
            <Show when={model.activeStep() === 4}><PermissionsStep model={model} /></Show>
            <MissingPluginSources model={model} />
            </Show>
          </div>
        </div>
      <Show when={model.closeRequested()}>
        <OnboardingCloseConfirmation model={model} />
      </Show>
      </Show>
    </DialogWindow>
  );
}

function OnboardingCloseConfirmation(props: { model: OnboardingWizardViewModel }) {
  let continueButton: HTMLButtonElement | undefined;
  return <DialogWindow class="onboarding__close-confirmation" role="alertdialog" size="small"
    title="Close setup?" description="You can reopen setup from System → Settings. Unsaved API keys will be cleared. Changes already saved will remain."
    closeLabel="Cancel closing setup" onClose={props.model.cancelClose} dismissOnOutside={false}
    initialFocus={() => continueButton} closeDisabled={props.model.busy()}>
    <div class="br-dialog__actions">
      <Button ref={continueButton} variant="secondary" onClick={props.model.cancelClose}>Continue setup</Button>
      <Button variant="primary" disabled={props.model.busy()} onClick={props.model.confirmClose}>Close setup</Button>
    </div>
  </DialogWindow>;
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

function RegistryStep(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <section
      class="onboarding__panel"
      role="region"
      aria-labelledby="onboarding-step-registry"
      hidden={model.activeStep() !== 0}
    >
      <StepHeading
        id="onboarding-step-registry"
        step="Step 1 of 5"
        title="Choose a plugin source"
        description="Use the official registry, connect a private registry, or explicitly continue with local source roots only."
      />
      <Show when={model.expanded()}>
        <RegistryManager
          operations={model.registryOperations}
          context="onboarding"
          onEnabledStateChange={model.setRegistryReady}
          onLocalOnlyChange={model.setLocalSourcesOnly}
          onContinueActionChange={model.setRegistryAction}
        />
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
      role="region"
      aria-labelledby="onboarding-step-inference"
      hidden={model.activeStep() !== 1}
    >
      <StepHeading
        id="onboarding-step-inference"
        step="Step 2 of 5"
        title="Choose inference"
        description="Select the providers and exact models Branespace should use for Agent responses, and choose an initial default. You can add or switch providers later in Branespace Settings, and choose a different profile or model for any run."
      />
      <p class="onboarding__provider-help">These providers are available during setup. Don’t see yours? Start with Ollama for local AI, or another provider below. After setup, browse the Plugin Registry for additional providers.</p>
      <ProviderSetupTable selection={selection} snapshot={props.snapshot} busy={model.busy()}
        runtimeSetup={model.runtimeSetup} prepareOllamaSetup={model.prepareOllamaSetup} useOllamaModels={model.useOllamaModels}
        discoveringProviderKey={model.activity()?.role === "inference" ? model.activity()?.providerKey : undefined}
        discoveryDisabled={(provider) => model.discoveryButtonDisabled("inference", provider)}
        discover={(key) => void model.configureAndDiscover("inference", key)} />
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
      role="region"
      aria-labelledby="onboarding-step-embedding"
      hidden={model.activeStep() !== 2}
    >
      <StepHeading
        id="onboarding-step-embedding"
        step="Step 3 of 5"
        title="Choose embeddings"
        description="Select the providers and exact models for semantic search, and choose an initial default. Reuse your inference connections or keep embeddings local. You can add or switch embedding profiles later in Branespace Settings."
      />
      <ProviderSetupTable selection={selection} snapshot={props.snapshot} busy={model.busy()}
        discoveringProviderKey={model.activity()?.role === "embedding" ? model.activity()?.providerKey : undefined}
        discoveryDisabled={(provider) => model.discoveryButtonDisabled("embedding", provider)}
        discover={(key) => void model.configureAndDiscover("embedding", key)} />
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
      role="region"
      aria-labelledby="onboarding-step-review"
      hidden={model.activeStep() !== 3}
    >
      <StepHeading
        id="onboarding-step-review"
        step="Step 4 of 5"
        title="Review your setup"
        description="Core will validate, install, configure, and compile these exact defaults."
      />
      <UiKeyValueTable class="onboarding__review-table" label="Default models">
          <Show when={model.inference.provider(model.inference.defaultKey())}>{(provider) => (
            <ReviewRow
              label="Default inference model"
              provider={provider().label}
              model={model.inference.draft(provider().providerKey).modelId || "No model selected"}
              local={provider().kind === "local"}
            />
          )}</Show>
          <Show when={model.embedding.provider(model.embedding.defaultKey())}>{(provider) => (
            <ReviewRow
              label="Default embedding model"
              provider={provider().label}
              model={model.embedding.draft(provider().providerKey).modelId || "No model selected"}
              local={provider().kind === "local"}
            />
          )}</Show>
      </UiKeyValueTable>
      <Accordion class="br-accordion onboarding__review-providers" collapsible>
        <Accordion.Item class="br-accordion__item" value="selected-providers">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">All selected providers<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable compact class="onboarding__review-table onboarding__review-table--compact" label="All selected providers">
              <For each={model.inference.providers()}>{(provider) => (
                <ReviewRow label="Inference" provider={provider.label}
                  model={model.inference.draft(provider.providerKey).modelId || "No model selected"}
                  local={provider.kind === "local"} />
              )}</For>
              <For each={model.embedding.providers()}>{(provider) => (
                <ReviewRow label="Embeddings" provider={provider.label}
                  model={model.embedding.draft(provider.providerKey).modelId || "No model selected"}
                  local={provider.kind === "local"} />
              )}</For>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
      </Accordion>
      <section
        class="onboarding__foundation-summary"
        aria-labelledby="onboarding-foundations-title"
      >
        <h4 id="onboarding-foundations-title">Core components</h4>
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
          keep that model path on this host. Saving creates defaults. The next
          step lets you review and explicitly authorize the profile and semantic permissions.
        </p>
      </div>
    </section>
  );
}

function PermissionsStep(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  const profile = model.profileAuthorization;
  return <section class="onboarding__panel" aria-labelledby="onboarding-step-permissions">
    <StepHeading id="onboarding-step-permissions" step="Step 5 of 5" title="Authorize your setup"
      description="Your defaults are saved. Review the conversation profile, then the conversation relevance and semantic indexing permissions below. Each permission remains separately revocable." />
    <section aria-label="Default conversation profile permissions">
      <h4>Conversation profile</h4>
      <p>Allows the selected model to use prior requests (including failed and cancelled turns), completed replies, and the memory and optional tools listed below. Context compaction retains private summaries in your selected database and makes separate, potentially billable summary calls to the selected model. Authorizing does not send a prompt. Selected files may need additional authorization when attached.</p>
      <Show when={profile.error()}>{text => <UiAlert severity="error">{text()}</UiAlert>}</Show>
      <Show when={profile.busy()}><UiLoadingIndicator label="Checking current profile permissions…" variant="linear" /></Show>
      <Show when={profile.authority()}>{authority => <>
        <UiKeyValueTable label="Conversation profile permissions" compact>
          <tr><th scope="row">Profile</th><td>{profile.name()}</td></tr>
          <tr><th scope="row">Model</th><td>{authority().modelId}</td></tr>
          <tr><th scope="row">Provider</th><td>{authority().modelProviderId}</td></tr>
          <tr><th scope="row">Data sharing</th><td>{egressLabel(authority().dataEgressClass)}</td></tr>
          <For each={authority().requiredGrants}>{grant => <tr>
            <th scope="row">{authorityGrantLabel(grant.kind)}</th>
            <td>{grant.state}<Show when={"providerId" in grant}>{"providerId" in grant ? ` · ${grant.providerId} · ${grant.modelId} · ${egressLabel(grant.dataEgressClass)}` : ""}</Show></td>
          </tr>}</For>
        </UiKeyValueTable>
        <p>These grants permit the exact recipients above to process the corresponding conversation or memory material. They persist until revoked or their bindings change.</p>
        <Accordion class="br-accordion" collapsible>
          <Accordion.Item class="br-accordion__item" value="profile-scope">
            <Accordion.Header class="br-accordion__heading">
              <Accordion.Trigger class="br-accordion__trigger">Exact profile scope<Icon name="plus" /></Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content class="br-accordion__content"><UiKeyValueTable label="Exact profile grants" compact>
              <tr><th scope="row">Binding</th><td><code>{authority().bindingDigest}</code></td></tr>
              <For each={authority().requiredGrants}>{grant => <tr><th scope="row">{authorityGrantLabel(grant.kind)}</th><td><code>{grant.authorityScopeDigest}</code></td></tr>}</For>
            </UiKeyValueTable></Accordion.Content>
          </Accordion.Item>
        </Accordion>
      </>}</Show>
      <div class="br-dialog__actions">
        <UiAsyncButton variant="secondary" disabled={model.busy()} onClick={() => profile.refresh()}>Refresh profile permissions</UiAsyncButton>
        <Show when={profile.authority() && !profile.ready()}><UiAsyncButton variant="primary" disabled={model.busy()} onClick={profile.authorize}>Authorize conversation profile</UiAsyncButton></Show>
        <Show when={profile.ready()}><span role="status">Conversation profile authorized</span></Show>
      </div>
    </section>
    <h4>Related items and semantic indexing</h4>
    <p>Review both categories. Embedding model access and permission to index each source are separate decisions. Indexing can begin in the background once authorized.</p>
    <SystemRelevancePermissionsPanel active={model.expanded()} authorityAvailable={model.relevanceAuthorizations() !== undefined}
      operations={model.relevanceAuthorizations()} focus={model.relevanceFocus()} moduleName={model.moduleName}
      onReadinessChanged={model.onRelevanceReadinessChanged} onAuthorizationChanged={model.onAuthorizationChanged} />
    <UiAlert severity={model.permissionsReady() ? "success" : "info"} role="status">
      {model.permissionsReady() ? "The profile and semantic permissions are authorized. Finish setup to start chatting. Related items become available as indexing completes."
        : "Finish setup becomes available after the permissions above are authorized. You can also close setup and finish these decisions later; the affected features will remain unavailable."}
    </UiAlert>
  </section>;
}

function WizardFooter(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <div class="onboarding__footer">
      <span>
        Step {model.activeStep() + 1} of {ONBOARDING_STEPS.length}
        <small>{ONBOARDING_STEPS[model.activeStep()]}</small>
      </span>
      <div>
        <Show when={model.activeStep() === 0 && model.snapshot()?.state === "configured" && model.snapshot()?.readinessState === "ready" && !model.snapshot()?.restartRequired}>
          <Button variant="secondary" disabled={model.busy()} onClick={model.reviewPermissions}>Review setup permissions</Button>
        </Show>
        <Button variant="secondary"
          class="shell-button"
          type="button"
          disabled={model.busy() || model.activeStep() === 0}
          onClick={model.goBack}
        >
          Back
        </Button>
        <Show when={model.activeStep() === 4} fallback={<Show
          when={model.activeStep() === 3}
          fallback={
            <Button variant="primary"
              class="shell-button shell-button--primary"
              type="button"
              disabled={model.busy()}
              onClick={model.goNext}
            >
              {model.activeStep() === 0
                ? model.registryAction()?.label ?? "Next: Inference"
                : `Next: ${ONBOARDING_STEPS[(model.activeStep() + 1) as OnboardingStepIndex]}`}
            </Button>
          }
        >
          <UiAsyncButton variant="primary"
            class="system-action shell-button shell-button--primary"
            type="button"
            disabled={model.busy() || model.stepIssue(3) !== undefined}
            onClick={model.finish}
          >
            Save and review permissions
          </UiAsyncButton>
        </Show>}>
          <UiAsyncButton variant="primary" disabled={model.busy() || !model.permissionsReady()} onClick={model.complete}>Finish setup</UiAsyncButton>
        </Show>
      </div>
    </div>
  );
}

function StepHeading(props: {
  id: string;
  step: string;
  title: string;
  description: string;
}) {
  return (
    <header class="onboarding__panel-heading">
      <p>{props.step}</p>
      <h3 id={props.id}>{props.title}</h3>
      <span>{props.description}</span>

    </header>
  );
}

function ReviewRow(props: {
  label: string;
  provider: string;
  model: string;
  local: boolean | undefined;
}) {
  return (
    <tr>
      <th scope="row">{props.label}</th>
      <td>
        <div class="onboarding__review-value">
          <span>
            <span class="onboarding__review-provider">{props.provider}</span>{" "}<code>({props.model})</code>
          </span>
          <span class="onboarding__review-path" classList={{ "is-local": props.local === true }}>
            {props.local === undefined ? "Incomplete" : props.local ? "Local path" : "Cloud egress"}
          </span>
        </div>
      </td>
    </tr>
  );
}
