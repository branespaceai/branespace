import { functionToolInputLabel, registeredToolModes } from "../configuration/functionToolInputSupport";
import { Show, createSignal } from "solid-js";
import { AgentModelGuidance } from "../../../ui/AgentModelGuidance";
import type { SystemProfilesController } from "../catalog/systemProfilesController";
import { profileModelChoice } from "../catalog/modelDiscovery";
import {
  computerOptionLabel,
  providerDisplayName,
  providerOptionLabel,
} from "../catalog/SystemProfilePresentation";
import type { RunFamily } from "./SystemRunProfilesPanel";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import type { OnboardingOperations, SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { NativeToolFields, nativeToolBindings, nativeToolLabel, type NativeToolBindings } from "../nativeTools/NativeToolFields";
import type { AgentToolSelection, FunctionToolExecutionProfile } from "../../../../contracts/functionTools/functionTools";
import { FunctionModelCheck, type ModelCheckOperations } from "../modelCheck/FunctionModelCheck";
import { ProfileToolRow } from "../configuration/ProfileToolRow";
import { AgentToolsFields, type AgentToolsDraft } from "../configuration/AgentToolsFields";
import { ProfileCheckbox, ProfileFetchButton, ProfileModelCombobox, ProfileSelect } from "../configuration/ProfileControls";
import {
  ProfileWizard,
  ProfileBasicsFields,
  ProfileReview,
  type ProfileRunType,
} from "../configuration/ProfileWizard";
import {
  ProfileMemoryFields,
  type ProfileMemoryManagement,
} from "../configuration/ProfileMemoryFields";

export function SystemRunProfileEditor(props: {
  readonly family: RunFamily;
  readonly createMode: boolean;
  readonly makeDefault: boolean;
  readonly operationsAvailable: boolean;
  readonly nativeToolOperations?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility"> & ModelCheckOperations;
  readonly agenticHostAvailable: boolean;
  readonly controller: SystemProfilesController;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly onFamilyChange: (family: ProfileRunType) => void;
  readonly functionTools?: FunctionToolProfileServices;
  readonly preset?: SequentialCompositionPreset;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onMakeDefaultChange: (makeDefault: boolean) => void;
  readonly onCancel: () => void;
  readonly onSubmit: (tools?: AgentToolSelection, nativeTools?: NativeToolBindings) => void;
}) {
  const controller = props.controller;
  const [step, setStep] = createSignal("basics");
  const [tools, setTools] = createSignal<AgentToolsDraft>({ names: [] });
  const [toolsBusy, setToolsBusy] = createSignal(false);
  const [toolsVisited, setToolsVisited] = createSignal(false);
  const [toolsOpen, setToolsOpen] = createSignal(false);
  const [nativeWorking, setNativeWorking] = createSignal(false);
  const [modelCheckWorking, setModelCheckWorking] = createSignal(false);
  type ModelInput = { agentId: string; providerId: string; modelId: string; mode: FunctionToolExecutionProfile; checkedGeneration?: string };
  const [input, setInput] = createSignal<ModelInput>();
  const selectedModel = () => ({ agentId: controller.agentProviderId(), providerId: controller.modelProviderId(), modelId: controller.modelId().trim() });
  const selectedInput = () => {
    const current = input();
    return current?.agentId === controller.agentProviderId() && current.providerId === controller.modelProviderId()
      && current.modelId === controller.modelId().trim() ? current : undefined;
  };
  const setInputMode = (mode: FunctionToolExecutionProfile) => setInput({ ...selectedModel(), mode });
  async function refreshCheckedModel(mode: FunctionToolExecutionProfile, checkedGeneration = controller.sequentialOptions()?.hostGenerationId) {
    const target = selectedModel();
    controller.keepAgentModel();
    await controller.discoverSequentialOptions(controller.memoryMode() === "bound", props.createMode);
    if (target.agentId === controller.agentProviderId() && target.providerId === controller.modelProviderId() && target.modelId === controller.modelId().trim())
      setInput({ ...target, mode, checkedGeneration });
  }
  const [nativeTools, setNativeTools] = createSignal(nativeToolBindings(props.preset));
  const [nativeBusy, setNativeBusy] = createSignal(false);
  const disabled = () =>
    !props.operationsAvailable ||
    controller.providersLoading() ||
    controller.presetsLoading() ||
    controller.busyPresetId() !== undefined;
  const modelReady = () =>
    !!controller.agentProviderId() &&
    !!controller.modelProviderId() &&
    !!controller.modelId().trim();
  const modelIssue = () => {
    if (!modelReady()) return "Choose an agent engine and an inference model.";
    if (!controller.agenticProviders()?.compactionProviders?.some(item => item.providerId === controller.compactionProviderId()))
      return "Choose a context compaction provider. Install and activate one in System → Modules if none is available.";
    if (props.family !== "sequential") return undefined;
    const options = controller.sequentialOptions();
    if (!options)
      return "Check the available models in Agent & model before continuing.";
    if (!options.modelOptions.some(
      item => item.modelProviderId === controller.modelProviderId() && item.modelId === controller.modelId(),
    )) return "The selected inference model is not in the current compatible choices. Fetch models to check this exact selection or explicitly choose another model. Your selection has been kept.";
    return undefined;
  };
  const memoryReady = () =>
    controller.memoryMode() === "disabled" ||
    (!!controller.memoryRecallProviderId() &&
      !!controller.memoryObserveProviderId() &&
      !!controller.memoryScopeId().trim());
  const memoryValidated = () =>
    controller.memoryMode() === "disabled" ||
    controller
      .sequentialOptions()
      ?.memoryBoundOptions.some(
        (item) =>
          item.memoryRecallProviderId === controller.memoryRecallProviderId() &&
          item.memoryObserveProviderId ===
            controller.memoryObserveProviderId() &&
          item.memoryScopeId === controller.memoryScopeId().trim(),
      );
  const computer = () =>
    controller
      .sequentialOptions()
      ?.computerOptions.find(
        (item) => item.computerSelectionId === controller.computerSelectionId(),
      );
  const compatibilityError = () => props.family === "sequential" ? controller.sequentialOptionsError() : undefined;
  const retryCompatibility = {
    label: "Retry compatibility check",
    onClick: () => void controller.discoverSequentialOptions(controller.memoryMode() === "bound", props.createMode),
  };
  const steps = () => [
    {
      id: "basics",
      title: "Purpose",
      description:
        "Give this profile a name and choose how you want the agent to work.",
      issue: !controller.compositionDisplayName().trim()
        ? "Give your profile a name to continue."
        : undefined,
    },
    {
      id: "model",
      title: "Agent & model",
      description:
        "The engine organizes the work. The model supplies the intelligence.",
      issue: compatibilityError() ?? modelIssue(),
      issueAction: compatibilityError() ? retryCompatibility : undefined,
    },
    ...(props.family === "sequential"
      ? [
          {
            id: "memory",
            title: "Memory",
            description:
              "Decide what this profile can remember between conversations.",
            issue: !memoryReady()
              ? "Choose a Memory provider and collection, or turn Memory off."
              : undefined,
          },
          {
            id: "computer",
            title: "Computer",
            description:
              "Choose the computer the agent can work on. Access still follows your permissions.",
            issue: compatibilityError() ?? (
              !computer() || !memoryValidated()
                ? "Load compatible capabilities, then choose a computer."
                : undefined),
            issueAction: compatibilityError() ? retryCompatibility : undefined,
          },
          {
            id: "tools",
            title: "Tools & connections",
            description: "Add tools to this profile, or continue with them off.",
            issue: tools().issue ?? (nativeBusy() && !nativeWorking() ? "Apply your model choice or cancel to continue." : undefined),
          },
        ]
      : []),
    {
      id: "review",
      title: "Review",
      description: props.createMode
        ? "Check your choices, then finish to save this profile."
        : "Review your changes. Saving keeps the profile’s identity and history.",
    },
  ];
  function changeStep(id: string) {
    if (props.family === "sequential" && id !== "basics" && id !== "model") controller.keepAgentModel();
    setStep(id);
    if (
      id === "computer" &&
      (!controller.sequentialOptions() || !memoryValidated()) &&
      memoryReady()
    )
      void controller.discoverSequentialOptions(
        controller.memoryMode() === "bound",
        props.createMode,
      );
  }
  function changeFamily(family: ProfileRunType) {
    setStep("basics");
    props.onFamilyChange(family);
  }
  const canCheck = () => props.nativeToolOperations?.reviewFunctionModel && props.nativeToolOperations?.checkFunctionModel;
  const modelCheck = (profile?: FunctionToolExecutionProfile, generation?: string) =>
    <FunctionModelCheck operations={props.nativeToolOperations!} providers={controller.agenticProviders()?.modelProviders ?? []}
      selectedModel={selectedModel()} disabled={disabled() || nativeWorking() || toolsBusy()} profile={profile}
      preferredMode={selectedInput()?.mode} onModeChange={setInputMode}
      modesForProvider={profile ? undefined : id => registeredToolModes(controller.agenticProviders(),
        controller.sequentialOptions()?.hostGenerationId, controller.agentProviderId(), id)}
      onWorking={busy => { setModelCheckWorking(busy); props.onBusyChange?.(busy || nativeWorking() || toolsBusy()); }}
      onSupported={mode => void refreshCheckedModel(mode, generation)} />;
  return (
    <ProfileWizard
      steps={steps()}
      step={step()}
      onStep={changeStep}
      editing={!props.createMode}
      busy={
        toolsBusy() || nativeWorking() || modelCheckWorking() || controller.busyPresetId() !== undefined ||
        controller.providersLoading() ||
        controller.presetsLoading()
      }
      canFinish={!disabled() && steps().every((item) => !item.issue)}
      onFinish={() => void (async () => {
        if (props.family === "sequential" && tools().prepare && !await tools().prepare!()) {
          setStep("tools");
          return;
        }
        props.onSubmit(props.family === "sequential" ? tools().selection : undefined,
          props.family === "sequential" ? nativeTools() : undefined);
      })()}
      onCancel={props.onCancel}
    >
      <section hidden={step() !== "basics"}>
        <ProfileBasicsFields
          name={controller.compositionDisplayName()}
          onName={controller.setCompositionDisplayName}
          family={props.family}
          onFamily={props.createMode ? changeFamily : undefined}
          disabled={disabled()}
        />
      </section>
      <section hidden={step() !== "model"}>
        <div class="profile-editor-fields">
          <ProfileSelect label="Agent engine" ariaLabel="Agent provider" required value={controller.agentProviderId()} disabled={disabled()}
            options={(controller.agenticProviders()?.agentProviders ?? []).map(provider => ({ value: provider.providerId, label: providerOptionLabel(provider, controller.agenticProviders()?.agentProviders ?? []) }))}
            onChange={value => {
              controller.setAgentProviderId(value);
              if (props.family === "sequential") {
                controller.invalidateSequentialOptions();
                void controller.discoverSequentialOptions(false, props.createMode);
              }
            }} />
          <Show when={props.family === "model-only"} fallback={<SequentialModelField controller={controller} createMode={props.createMode} disabled={disabled()} />}>
            <ProfileSelect label="Inference provider" required value={controller.modelProviderId()} disabled={disabled()}
              options={(controller.agenticProviders()?.modelProviders ?? []).map(provider => ({ value: provider.providerId, label: providerOptionLabel(provider, controller.agenticProviders()?.modelProviders ?? []) }))}
              onChange={value => { controller.setModelProviderId(value); controller.setModelId(""); controller.setModelOptions([]); }} />
            <div class="profile-editor-fields__wide">
              <ProfileModelCombobox label="Inference model ID" value={controller.modelId()} disabled={disabled()}
                allowCustom
                options={controller.modelOptions().map(profileModelChoice)}
                onChange={controller.setModelId} />
            </div>
            <ProfileFetchButton busy={controller.busyPresetId() === "composition-options"}
              disabled={disabled() || !props.agenticHostAvailable || !controller.modelProviderId()}
              onClick={() => void controller.discoverModelOptions()} />
          </Show>
          <Show when={props.family === "sequential" && step() === "model" && canCheck()}>{modelCheck()}</Show>
        </div>
        <ProfileSelect label="Context compaction" required value={controller.compactionProviderId()} disabled={disabled()}
          options={(controller.agenticProviders()?.compactionProviders ?? []).map(item => ({ value: item.providerId, label: providerDisplayName(item.providerId, item.providerPluginId) }))}
          onChange={controller.setCompactionProviderId} />
        <p class="profile-wizard__hint">Keeps long conversations within the selected model’s context window. Adjust unknown-model limits and model overrides in the compaction module’s settings.</p>
        <Show when={controller.modelDiscoveryWarning()}>{warning => <p role="status" class="profile-wizard__hint">{warning()}</p>}</Show>
        <p class="profile-wizard__hint">Providers use their saved connections. Remote models receive the context needed for your request and may charge for usage.</p>
      </section>
      <Show when={props.family === "sequential"}>
        <section hidden={step() !== "memory"}>
          <ProfileMemoryFields
            providers={controller.agenticProviders()}
            management={props.memoryManagement}
            mode={controller.memoryMode()}
            recallId={controller.memoryRecallProviderId()}
            observeId={controller.memoryObserveProviderId()}
            scope={controller.memoryScopeId()}
            disabled={disabled()}
            onMode={(value) => {
              controller.setMemoryMode(value);
              controller.invalidateSequentialOptions();
            }}
            onProvider={(recall, observe) => {
              controller.setMemoryRecallProviderId(recall);
              controller.setMemoryObserveProviderId(observe);
              controller.invalidateSequentialOptions();
            }}
            onScope={(value) => {
              controller.setMemoryScopeId(value);
              controller.invalidateSequentialOptions();
            }}
          />
        </section>
        <section hidden={step() !== "computer"}>
          <div class="profile-editor-fields">
            <ComputerField controller={controller} disabled={disabled()} />
          </div>
          <p class="profile-wizard__hint">
            The computer provider determines where commands run and what
            isolation is available. Selecting a computer does not grant
            unrestricted access.
          </p>
          <ProfileFetchButton label="Refresh compatible capabilities" busy={controller.busyPresetId() === "sequential-options"}
            disabled={disabled() || !memoryReady() || !controller.agentProviderId()}
            onClick={() => void controller.discoverSequentialOptions(controller.memoryMode() === "bound", props.createMode)} />
        </section>
        <section hidden={step() !== "tools"}>
          <NativeToolFields operations={props.nativeToolOperations} value={nativeTools()} disabled={disabled() || toolsBusy() || modelCheckWorking()}
            chatModel={{ providerId: controller.modelProviderId(), modelId: controller.modelId() }}
            onChange={setNativeTools} onBusy={setNativeBusy} onWorking={busy => { setNativeWorking(busy); props.onBusyChange?.(busy || toolsBusy()); }} />
          <ProfileToolRow title="Tools from apps & connections" icon="link" summary={tools().names.join(", ") || "None selected"}
            expanded={toolsOpen()} action={toolsOpen() ? "Close tools" : "Browse tools"} disabled={disabled() || nativeWorking() || toolsBusy() || modelCheckWorking()}
            onToggle={() => { setToolsVisited(true); setToolsOpen(!toolsOpen()); }}>
          <Show when={toolsVisited()}>
            <AgentToolsFields
              services={props.functionTools} providers={controller.agenticProviders()}
              agentProviderId={controller.agentProviderId()}
              modelProviderId={controller.modelProviderId()}
              modelId={controller.modelId()}
              hasNativeTools={!!(nativeTools().imageGenerationModelId || nativeTools().webSearchModelId)}
              input={selectedInput()} onInputChange={setInputMode}
              active={step() === "tools" && toolsOpen()}
              presetId={props.preset?.presetId}
              presetRevision={props.preset?.revision}
              disabled={disabled() || nativeWorking() || modelCheckWorking()}
              onChooseModel={() => changeStep("model")} onChange={setTools}
              renderModelCheck={canCheck() ? modelCheck : undefined}
              onBusyChange={(busy) => {
                setToolsBusy(busy);
                props.onBusyChange?.(busy || nativeWorking() || modelCheckWorking());
              }}
            />
          </Show>
          </ProfileToolRow>
        </section>
      </Show>
      <section hidden={step() !== "review"}>
        <Show when={step() === "review" && props.family === "sequential" && controller.agentModelHint()}>
          {hint => <p class="profile-wizard__hint">{hint()}</p>}
        </Show>
        <ProfileReview
          items={[
            { label: "Profile", value: controller.compositionDisplayName() },
            {
              label: "Run type",
              value:
                props.family === "model-only"
                  ? "Basic Inference"
                  : "Agent",
            },
            {
              label: "Agent",
              value: providerDisplayName(
                controller.agentProviderId(),
                controller
                  .agenticProviders()
                  ?.agentProviders.find(
                    (item) => item.providerId === controller.agentProviderId(),
                  )?.providerPluginId ?? "",
              ),
            },
            { label: "Model", value: controller.modelId() },
            ...(props.family === "sequential" && tools().selection
              ? [{ label: "Conversation inputs", value: functionToolInputLabel(tools().selection!.executionProfile) }] : []),
            { label: "Context compaction", value: controller.compactionProviderId() },
            { label: "Inference provider", value: providerDisplayName(controller.modelProviderId(),
              controller.agenticProviders()?.modelProviders.find(item => item.providerId === controller.modelProviderId())?.providerPluginId ?? "") },
            ...(props.family === "sequential"
              ? [
                  {
                    label: "Memory",
                    value:
                      controller.memoryMode() === "bound"
                        ? `Collection · ${controller.memoryScopeId()}`
                        : "Off",
                  },
                  {
                    label: "Computer",
                    value: computer()
                      ? computerOptionLabel(computer()!)
                      : "Not selected",
                  },
                  { label: "Tools", value: tools().names.join(", ") || "None selected" },
                  { label: "Image generation", value: nativeToolLabel(nativeTools(), "image") },
                  { label: "Web search", value: nativeToolLabel(nativeTools(), "web") },
                ]
              : []),
          ]}
        />
        <Show when={props.createMode}>
          <ProfileCheckbox label="Use as the default" checked={props.makeDefault} disabled={disabled()} onChange={props.onMakeDefaultChange} />
          <p class="profile-wizard__hint">Default for {props.family === "model-only" ? "Basic Inference" : "Agent runs"}. Defaults for other run types stay as they are.</p>
        </Show>
        <p class="profile-wizard__hint">
          Saving a profile does not start an agent or grant new permissions.
        </p>
      </section>
    </ProfileWizard>
  );
}
function SequentialModelField(props: { readonly controller: SystemProfilesController; readonly createMode: boolean; readonly disabled: boolean }) {
  const c = props.controller;
  const choices = () => {
    const options = c.modelOptions().map(profileModelChoice);
    for (const item of c.sequentialOptions()?.modelOptions ?? []) {
      if (item.modelProviderId === c.modelProviderId() && !options.some(option => option.value === item.modelId)) {
        options.push({ value: item.modelId, label: item.modelId, description: "Compatible profile model" });
      }
    }
    return options;
  };
  return <>
    <ProfileSelect label="Inference provider" required value={c.modelProviderId()} disabled={props.disabled}
      options={(c.agenticProviders()?.modelProviders ?? []).map(provider => ({ value: provider.providerId, label: providerOptionLabel(provider, c.agenticProviders()?.modelProviders ?? []) }))}
      onChange={value => {
        if (value === c.modelProviderId()) return;
        c.setModelProviderId(value); c.resetAgentModel(); c.setModelOptions([]); c.invalidateSequentialOptions();
      }} />
    <div class="profile-editor-fields__column">
      <ProfileModelCombobox label="Inference model" ariaLabel="Autonomous inference model" value={c.modelId()}
        disabled={props.disabled || !c.modelProviderId()} allowCustom options={choices()}
        placeholder="Search models or enter an exact model ID…" onChange={c.setModelId} />
      <ProfileFetchButton busy={c.busyPresetId() === "sequential-options"}
        disabled={props.disabled || !c.agentProviderId()}
        onClick={() => void c.discoverSequentialOptions(c.memoryMode() === "bound", props.createMode, true)} />
      <AgentModelGuidance models={c.localAgentModels()} value={c.modelId()} disabled={props.disabled}
        onChoose={c.setModelId} fallback="Fetch models or enter an exact ID. Branespace checks it before saving." />
    </div>
  </>;
}
function ComputerField(props: { readonly controller: SystemProfilesController; readonly disabled: boolean }) {
  const c = props.controller;
  return <ProfileSelect label="Computer resource" required value={c.computerSelectionId()} disabled={props.disabled || !c.sequentialOptions()?.computerOptions.length}
    placeholder="Fetch compatible resources…"
    options={(c.sequentialOptions()?.computerOptions ?? []).map(option => ({ value: option.computerSelectionId, label: computerOptionLabel(option) }))}
    onChange={c.setComputerSelectionId} />;
}
