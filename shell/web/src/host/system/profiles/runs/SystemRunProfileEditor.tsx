import { Show, createSignal } from "solid-js";
import type { SystemProfilesController } from "../catalog/systemProfilesController";
import {
  computerOptionLabel,
  providerDisplayName,
  providerOptionLabel,
  sequentialModelKey,
} from "../catalog/SystemProfilePresentation";
import type { RunFamily } from "./SystemRunProfilesPanel";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import type { SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import type { AgentToolSelection } from "../../../../contracts/functionTools/functionTools";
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
  readonly agenticHostAvailable: boolean;
  readonly controller: SystemProfilesController;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly onFamilyChange: (family: RunFamily) => void;
  readonly functionTools?: FunctionToolProfileServices;
  readonly preset?: SequentialCompositionPreset;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onMakeDefaultChange: (makeDefault: boolean) => void;
  readonly onCancel: () => void;
  readonly onSubmit: (tools?: AgentToolSelection) => void;
}) {
  const controller = props.controller;
  const [step, setStep] = createSignal("basics");
  const [tools, setTools] = createSignal<AgentToolsDraft>({ names: [] });
  const [toolsBusy, setToolsBusy] = createSignal(false);
  const [toolsVisited, setToolsVisited] = createSignal(false);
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
    if (props.family === "sequential" && !controller.sequentialOptions()?.modelOptions.some(
      item => item.modelProviderId === controller.modelProviderId() && item.modelId === controller.modelId(),
    )) return "The selected inference model is not in the current compatible choices. Fetch models again or explicitly choose another model. Your selection has been kept.";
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
      issue: modelIssue(),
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
            issue:
              !computer() || !memoryValidated()
                ? "Load compatible capabilities, then choose a computer."
                : undefined,
          },
          {
            id: "tools",
            title: "Tools & connections",
            description: "Load tools from a connection or installed integration, then select the ones this agent may use. You can also continue without tools.",
            issue: tools().issue,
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
    setStep(id);
    if (id === "tools") setToolsVisited(true);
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
    props.onFamilyChange(family === "model-only" ? "model-only" : "sequential");
  }
  return (
    <ProfileWizard
      steps={steps()}
      step={step()}
      onStep={changeStep}
      editing={!props.createMode}
      busy={
        toolsBusy() || controller.busyPresetId() !== undefined ||
        controller.providersLoading() ||
        controller.presetsLoading()
      }
      canFinish={!disabled() && steps().every((item) => !item.issue)}
      onFinish={() => void (async () => {
        if (props.family === "sequential" && tools().prepare && !await tools().prepare!()) {
          setStep("tools");
          return;
        }
        props.onSubmit(props.family === "sequential" ? tools().selection : undefined);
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
          <Show when={props.family === "model-only"} fallback={<SequentialModelField controller={controller} disabled={disabled()} />}>
            <ProfileSelect label="Inference provider" required value={controller.modelProviderId()} disabled={disabled()}
              options={(controller.agenticProviders()?.modelProviders ?? []).map(provider => ({ value: provider.providerId, label: providerOptionLabel(provider, controller.agenticProviders()?.modelProviders ?? []) }))}
              onChange={value => { controller.setModelProviderId(value); controller.setModelId(""); controller.setModelOptions([]); }} />
            <div class="profile-editor-fields__wide">
              <ProfileModelCombobox label="Inference model ID" value={controller.modelId()} disabled={disabled()}
                allowCustom={controller.modelOptions().length === 0}
                options={controller.modelOptions().map(option => ({ value: option.modelId, label: option.modelId }))}
                onChange={controller.setModelId} />
            </div>
            <ProfileFetchButton busy={controller.busyPresetId() === "composition-options"}
              disabled={disabled() || !props.agenticHostAvailable || !controller.modelProviderId()}
              onClick={() => void controller.discoverModelOptions()} />
          </Show>
        </div>
        <Show when={props.family === "sequential"}>
          <ProfileFetchButton busy={controller.busyPresetId() === "sequential-options"}
            disabled={disabled() || !controller.agentProviderId()}
            onClick={() => void controller.discoverSequentialOptions(controller.memoryMode() === "bound", props.createMode)} />
        </Show>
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
          <Show when={toolsVisited()}>
            <AgentToolsFields
              services={props.functionTools}
              agentProviderId={controller.agentProviderId()}
              modelProviderId={controller.modelProviderId()}
              modelId={controller.modelId()}
              presetId={props.preset?.presetId}
              presetRevision={props.preset?.revision}
              disabled={disabled()}
              onChange={setTools}
              onBusyChange={(busy) => {
                setToolsBusy(busy);
                props.onBusyChange?.(busy);
              }}
            />
          </Show>
        </section>
      </Show>
      <section hidden={step() !== "review"}>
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
function SequentialModelField(props: { readonly controller: SystemProfilesController; readonly disabled: boolean }) {
  const c = props.controller;
  return <ProfileModelCombobox label="Inference model" ariaLabel="Autonomous inference model" value={c.modelId() ? sequentialModelKey(c.modelProviderId(), c.modelId()) : ""}
    disabled={props.disabled || !c.sequentialOptions()?.modelOptions.length}
    options={(c.sequentialOptions()?.modelOptions ?? []).map(option => {
      const provider = c.agenticProviders()?.modelProviders.find(item => item.providerId === option.modelProviderId);
      return { value: sequentialModelKey(option.modelProviderId, option.modelId), label: provider ? `${providerDisplayName(provider.providerId, provider.providerPluginId)} (${option.modelId})` : option.modelId };
    })}
    onChange={value => {
      const selected = c.sequentialOptions()?.modelOptions.find(option => sequentialModelKey(option.modelProviderId, option.modelId) === value);
      c.setModelProviderId(selected?.modelProviderId ?? ""); c.setModelId(selected?.modelId ?? "");
    }} />;
}
function ComputerField(props: { readonly controller: SystemProfilesController; readonly disabled: boolean }) {
  const c = props.controller;
  return <ProfileSelect label="Computer resource" required value={c.computerSelectionId()} disabled={props.disabled || !c.sequentialOptions()?.computerOptions.length}
    placeholder="Fetch compatible resources…"
    options={(c.sequentialOptions()?.computerOptions ?? []).map(option => ({ value: option.computerSelectionId, label: computerOptionLabel(option) }))}
    onChange={c.setComputerSelectionId} />;
}
