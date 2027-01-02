import type { RuntimeSetupOperations } from "../../../contracts/onboarding/runtimeSetup";
import { Accordion, Button, DialogWindow, Icon, SegmentedControl } from "@brane-uikit";
import { For, Show, createEffect, createSignal, type Accessor } from "solid-js";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { SystemManagedWorkspacesPanel } from "../../system/managed/SystemManagedWorkspacesPanel";

import type {
  OnboardingProviderStatus,
  OnboardingSnapshot,
  WindowsPowerShellOperations,
} from "../../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import { OnboardingPermissionFooter, OnboardingPermissionsStep } from "./OnboardingPermissionsStep";
import type { OnboardingPermissionReview } from "./onboardingPermissionReview";
import type { OnboardingProfileAuthorization } from "./onboardingHelpers";
import { SetupStatus } from "./OnboardingStatus";
import { RegistryManager } from "../../system/plugins/registries/RegistryManager";
import type { RegistryContinueAction } from "../../system/plugins/registries/registryManagerController";
import { InfoIcon } from "../../system/plugins/registries/RegistryPresentation";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import { ProviderSetupTable } from "../providers/ProviderSetupTable";
import type { ProviderRole, ProviderSelection } from "../providers/providerSelection";
import { MissingPluginSources, OnboardingPluginRepairActions } from "./OnboardingNotices";
import { WindowsPowerShellSetup } from "../computer/WindowsPowerShellSetup";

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
  readonly snapshotFresh: Accessor<boolean>;
  readonly chatOnly: Accessor<boolean>;
  readonly chooseChatOnly: () => void;
  readonly chooseStandard: () => void;
  readonly checkLabel: Accessor<string | undefined>;
  readonly checkSavedSetup: () => Promise<void>;
  readonly operationsAvailable: Accessor<boolean>;
  readonly runtimeSetup?: RuntimeSetupOperations;
  readonly prepareOllamaSetup: (signal: AbortSignal) => Promise<boolean>;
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
  readonly permissionReview: OnboardingPermissionReview;
  readonly clearPermissionNotice: () => void;
  readonly moduleName?: (pluginId: string) => string | undefined;
}

interface OnboardingWizardViewProps {
  readonly model: OnboardingWizardViewModel;
  readonly windowsPowerShell?: WindowsPowerShellOperations;
  readonly shellSaved?: () => void;
  readonly shellSaving?: (saving: boolean) => void;
  readonly managedContexts?: ManagedContextOperations;
}

const ONBOARDING_STEPS = ["Registry", "Inference", "Embeddings", "Review", "Permissions"] as const;

function stepNumber(model: OnboardingWizardViewModel, step: OnboardingStepIndex): string {
  return `Step ${step + 1 - (model.chatOnly() && step > 2 ? 1 : 0)} of ${model.chatOnly() ? 4 : 5}`;
}

export function OnboardingWizardView(props: OnboardingWizardViewProps) {
  const model = props.model;
  const [managed, setManaged] = createSignal(false);
  let layout: HTMLDivElement | undefined;
  createEffect(() => {
    if (!model.expanded()) {
      layout = undefined;
      setManaged(false);
      return;
    }
    model.activeStep();
    const body = layout?.closest<HTMLElement>(".br-dialog-window__body");
    if (body) body.scrollTop = 0;
  });
  return (
    <DialogWindow class={model.activeStep() === 4 ? "onboarding onboarding--permissions" : "onboarding"}
      open={model.expanded()} size={model.activeStep() === 4 ? "medium" : "wide"} fill
      title={model.activeStep() === 4 ? "Branespace setup" : "branespace.ai setup - onboarding Wizard"} titleId="onboarding-title"
      headerActions={<Show when={model.activeStep() === 4}><span class="br-caption">{stepNumber(model, 4)}</span></Show>}
      closeLabel="Close" closeDisabled={model.busy()} dismissOnOutside={false} onClose={model.close}
      initialFocus={() => document.getElementById("onboarding-title") ?? undefined}
      titleAccessory={<UiTooltip material="glass" label={model.chatOnly() ? "Choose a plugin source and a chat model, save the profile, then review its permissions." : "Set up Branespace in five steps: choose where to discover plugins, connect a provider and model for Agent responses, choose a separate provider and model for semantic search, review and save your defaults, then explicitly authorize their permissions. Next checks your chosen registry and lets you confirm its identity before it is saved. The Branespace app includes the starter plugins; choosing a registry does not install additional plugins. You can change model defaults later in Settings."}>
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
              !model.chatOnly() && !model.error() && !model.progress() &&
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
            <div><Button variant="secondary" onClick={() => setManaged(false)}>Continue personal setup</Button></div>
          </div>}><Show when={model.activeStep() === 4} fallback={<WizardFooter model={model} />}>
            <OnboardingPermissionFooter model={model} />
          </Show></Show>
        </div>
      }>
      <Show when={model.expanded()}>
        <div class="onboarding__layout" ref={layout}>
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
            <Show when={!model.operationsAvailable() && !model.checkLabel()}>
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
                <Show when={!managed()}><p class="br-caption">Personal uses the database selected for this Branespace installation. No braneID account is needed.</p></Show>
              </section>
              <Show when={!managed() && model.snapshot()?.windowsSetupChoice &&
                model.snapshot()?.chatOnlyState !== "unavailable"}>
                <section class="onboarding__workspace-choice" aria-label="Personal setup options">
                  <h3>Computer access</h3>
                  <p>Full setup lets your Agent propose local commands. You can enable them at the permissions step and review each one before it runs.</p>
                  <Button variant={model.chatOnly() ? "secondary" : "primary"} aria-pressed={!model.chatOnly()}
                    disabled={model.busy()} onClick={model.chooseStandard}>Full setup</Button>
                  <Button variant={model.chatOnly() ? "primary" : "secondary"} aria-pressed={model.chatOnly()}
                    disabled={model.busy()} onClick={model.chooseChatOnly}>Chat only</Button>
                </section>
              </Show>
              <Show when={!managed() && !model.snapshot()?.windowsSetupChoice && model.snapshot()?.chatOnlyState === "available"}>
                <section class="onboarding__workspace-choice" aria-label="Chat setup for this Windows account">
                  <h3>Computer access needs attention</h3>
                  <p>Check for updates to Branespace and its Windows Computer plugin to enable computer access. You can continue with chat now.</p>
                  <Show when={model.pluginRepairAvailable()}>
                    <Button variant="secondary" disabled={model.busy()} onClick={() => model.openPluginRepair("ai.branespace.provider.computer.local_windows")}>Review Windows Computer plugin</Button>
                  </Show>
                  <Button variant={model.chatOnly() ? "secondary" : "primary"} aria-pressed={model.chatOnly()}
                    disabled={model.busy()} onClick={model.chooseChatOnly}>Chat only</Button>
                </section>
              </Show>
              <Show when={managed()}>
                <SystemManagedWorkspacesPanel operations={props.managedContexts} active={model.expanded() && managed()} onboarding />
              </Show>
            </Show>
            <Show when={!managed()}>
            <RegistryStep model={model} />
            <Show when={model.registryStepReady() && model.snapshotFresh() && model.snapshot()}>
              {(snapshot) => (
                <>
                  <InferenceStep model={model} snapshot={snapshot()} />
                  <Show when={!model.chatOnly()}><EmbeddingStep model={model} snapshot={snapshot()} /></Show>
                  <ReviewStep model={model} snapshot={snapshot()} />
                </>
              )}
            </Show>
            <Show when={model.activeStep() === 4}><OnboardingPermissionsStep model={model} /></Show>
            <Show when={model.activeStep() === 4 && model.chatOnly() && model.snapshot()?.windowsSetupChoice &&
              model.snapshot()?.chatOnlyState === "profile_configured"}>
              <Button variant="secondary" disabled={model.busy()} onClick={model.chooseStandard}>Set up computer access</Button>
            </Show>
            <Show when={model.expanded() && !model.chatOnly() &&
              (model.snapshot()?.chatOnlyState === "unavailable" || model.snapshot()?.windowsSetupChoice) &&
              (model.activeStep() === 4 || (model.activeStep() === 0 && model.snapshot()?.state === "configured")) &&
              model.snapshot()?.foundations.some(item => item.required && item.pluginId === "ai.branespace.provider.computer.local_windows") &&
              props.windowsPowerShell}>{ops =>
              <WindowsPowerShellSetup operations={ops()} onSaved={props.shellSaved} onSaving={props.shellSaving} />
            }</Show>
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
  if (snapshot.readinessBlockers.length === 1 && snapshot.readinessBlockers[0]?.code === "sequential_default_missing") {
    return "No default Agent profile is set. Check that the selected providers are running and their models are available. Review your saved choices before continuing.";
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
        step={stepNumber(model, 0)}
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

function providerSelectionLocked(model: OnboardingWizardViewModel): boolean {
  return model.busy() && model.activity()?.kind !== "discovering_models";
}

function OllamaGuidance(props: { model: OnboardingWizardViewModel; inference?: boolean }) {
  const model = props.model;
  const provider = () => model.inference.provider("ollama");
  const canSetUp = () => model.runtimeSetup && provider()?.supportState === "supported" && provider()?.modelProviderId;
  const repeatedChatModel = () => {
    const draft = model.embedding.draft("ollama");
    return !props.inference && !model.chatOnly() && model.inference.selected("ollama") &&
      model.embedding.selected("ollama") && draft.manualModel && draft.modelId.trim() !== "" &&
      draft.modelId.trim() === model.inference.draft("ollama").modelId.trim();
  };
  return <>
    <Show when={repeatedChatModel()}>
      <UiAlert severity="warning">You entered the same Ollama model for chat and embeddings. Check that it supports embeddings or choose an embedding model from Fetch models.</UiAlert>
    </Show>
    <p class="onboarding__provider-help">
      <Show when={canSetUp()} fallback="To use Ollama, install and start Ollama on the computer running Branespace. Check its server address and choose Fetch models.">
        {props.inference
          ? <>For local AI, select Ollama, open <strong>Set up local Ollama</strong>, enter a model ID and choose <strong>Check and review setup</strong>. Local models need no cloud API key.
            {!model.chatOnly() && " Deselect any cloud providers you don’t want to configure."}</>
          : "A saved connection doesn’t confirm Ollama is running. Start it at the saved address or use Back to return to Inference. Select Ollama, open Set up local Ollama, enter a model ID and choose Check and review setup."}
        <Show when={!props.inference && !model.inference.selected("ollama")}>
          {" "}For embeddings only, keep your current chat provider. After verification, skip Use these models, deselect Ollama in Inference and choose Fetch models in Embeddings.
        </Show>
      </Show>
    </p>
  </>;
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
        step={stepNumber(model, 1)}
        title="Choose inference"
        description={model.chatOnly() ? "Choose one provider and the model that will receive your chat messages." : "Select the providers and exact models Branespace should use for Agent responses, and choose an initial default. You can add or switch providers later in Branespace Settings, and choose a different profile or model for any run."}
      />
      <Show when={selection.provider("ollama")?.supportState === "supported" && selection.provider("ollama")?.modelProviderId &&
          (model.runtimeSetup || selection.selected("ollama"))}>
        <OllamaGuidance model={model} inference />
      </Show>
      <p class="onboarding__provider-help">After setup, browse the Plugin Registry for additional providers.</p>
      <ProviderSetupTable selection={selection} snapshot={props.snapshot} busy={model.busy()}
        selectionLocked={providerSelectionLocked(model)}
        single={model.chatOnly()} runtimeSetup={model.runtimeSetup} prepareOllamaSetup={model.prepareOllamaSetup} useOllamaModels={model.useOllamaModels}
        ollamaEmbeddingModel={model.embedding.draft("ollama").modelId}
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
      <Show when={selection.selected("ollama")}><OllamaGuidance model={model} /></Show>
      <ProviderSetupTable selection={selection} snapshot={props.snapshot} busy={model.busy()}
        selectionLocked={providerSelectionLocked(model)}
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
        step={stepNumber(model, 3)}
        title="Review your setup"
        description={model.chatOnly() ? "Save a Basic Inference Profile for text chat. This profile uses no local commands." : "Branespace will check your choices, install the required components and save these defaults."}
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
          <Show when={!model.chatOnly() && model.embedding.provider(model.embedding.defaultKey())}>{(provider) => (
            <ReviewRow
              label="Default embedding model"
              provider={provider().label}
              model={model.embedding.draft(provider().providerKey).modelId || "No model selected"}
              local={provider().kind === "local"}
            />
          )}</Show>
      </UiKeyValueTable>
      <Show when={!model.chatOnly() && model.inference.modelHint(model.inference.defaultKey())}>
        {hint => <p class="br-caption">{hint()}</p>}
      </Show>
      <Show when={!model.checkLabel() && (model.inference.selected("ollama") || (!model.chatOnly() && model.embedding.selected("ollama")))}>
        <OllamaGuidance model={model} />
      </Show>
      <Show when={!model.chatOnly()}><Accordion class="br-accordion onboarding__review-providers" collapsible>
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
        <h4 id="onboarding-foundations-title">Branespace components</h4>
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
      </section></Show>
      <div class="onboarding__review-note">
        <span aria-hidden="true">i</span>
        <p>
          Cloud providers receive the request data sent to them. Local providers
          keep that model path on this host. {model.chatOnly()
            ? "Saving configures your profile. Review model and conversation access before sending your first message."
            : "Saving creates defaults. The next step lets you review and explicitly authorize the profile and semantic permissions."}
        </p>
      </div>
    </section>
  );
}


function WizardFooter(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <div class="onboarding__footer">
      <span>
        {stepNumber(model, model.activeStep())}
        <small>{ONBOARDING_STEPS[model.activeStep()]}</small>
      </span>
      <div>
        <Show when={model.activeStep() === 0 && model.snapshot()?.state === "configured" && model.snapshot()?.readinessState === "ready" && !model.snapshot()?.restartRequired}>
          <Button variant="secondary" disabled={model.busy()} onClick={model.reviewPermissions}>Review setup permissions</Button>
        </Show>
        <Button variant="secondary"
          class="shell-button"
          type="button"
          disabled={model.busy() || model.activeStep() === 0 || !!model.checkLabel()}
          onClick={model.goBack}
        >
          Back
        </Button>
        <Show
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
                : `Next: ${model.chatOnly() && model.activeStep() === 1 ? "Review" : ONBOARDING_STEPS[(model.activeStep() + 1) as OnboardingStepIndex]}`}
            </Button>
          }
        >
          <UiAsyncButton variant="primary"
            class="system-action shell-button shell-button--primary"
            type="button"
            disabled={model.busy() || !model.operationsAvailable() || (!model.checkLabel() && model.stepIssue(3) !== undefined)}
            onClick={() => model.checkLabel() ? model.checkSavedSetup() : model.finish()}
          >
            {model.checkLabel() ?? "Save and review permissions"}
          </UiAsyncButton>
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
