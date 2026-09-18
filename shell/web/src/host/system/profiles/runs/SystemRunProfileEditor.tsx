import { Show, For, createSignal } from "solid-js";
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
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";
import {
  ProfileWizard,
  ProfileBasicsFields,
  ProfileFieldLabel,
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
      issue: !modelReady()
        ? "Choose an agent engine and an inference model."
        : undefined,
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
  const loadingLabel = () =>
    controller.busyPresetId() === undefined
      ? undefined
      : controller.busyPresetId()?.endsWith("options")
        ? "Loading compatible choices…"
        : "Saving profile…";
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
      notices={
        <Show when={loadingLabel()}>
          {(label) => <UiLoadingIndicator label={label()} variant="linear" />}
        </Show>
      }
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
          <label>
            <ProfileFieldLabel
              label="Agent engine"
              help="The installed engine that plans and carries out the work. It is separate from the AI model."
            />
            <select
              aria-label="Agent provider"
              value={controller.agentProviderId()}
              disabled={disabled()}
              onChange={(event) => {
                controller.setAgentProviderId(event.currentTarget.value);
                if (props.family === "sequential") {
                  controller.invalidateSequentialOptions();
                  void controller.discoverSequentialOptions(
                    false,
                    props.createMode,
                  );
                }
              }}
            >
              <option value="" disabled>
                Choose an Agent engine
              </option>
              <For each={controller.agenticProviders()?.agentProviders ?? []}>
                {(provider) => (
                  <option value={provider.providerId}>
                    {providerOptionLabel(
                      provider,
                      controller.agenticProviders()?.agentProviders ?? [],
                    )}
                  </option>
                )}
              </For>
            </select>
          </label>

          <Show
            when={props.family === "model-only"}
            fallback={
              <SequentialModelField
                controller={controller}
                disabled={disabled()}
              />
            }
          >
            <label>
              <ProfileFieldLabel
                label="Inference provider"
                help="The service that runs the model. Remote providers receive the context needed to answer your request and may charge for usage."
              />
              <select
                aria-label="Inference provider"
                value={controller.modelProviderId()}
                disabled={disabled()}
                onChange={(event) => {
                  controller.setModelProviderId(event.currentTarget.value);
                  controller.setModelId("");
                  controller.setModelOptions([]);
                }}
              >
                <For each={controller.agenticProviders()?.modelProviders ?? []}>
                  {(provider) => (
                    <option value={provider.providerId}>
                      {providerOptionLabel(
                        provider,
                        controller.agenticProviders()?.modelProviders ?? [],
                      )}
                    </option>
                  )}
                </For>
              </select>
            </label>
            <label>
              <ProfileFieldLabel
                label="Inference model"
                help="The model used for reasoning and responses. Available models depend on your saved provider connection."
              />
              <Show
                when={controller.modelOptions().length > 0}
                fallback={
                  <input
                    aria-label="Inference model ID"
                    value={controller.modelId()}
                    placeholder="Enter an exact model ID"
                    disabled={disabled()}
                    onInput={(event) =>
                      controller.setModelId(event.currentTarget.value)
                    }
                  />
                }
              >
                <select
                  aria-label="Inference model ID"
                  value={controller.modelId()}
                  disabled={disabled()}
                  onChange={(event) =>
                    controller.setModelId(event.currentTarget.value)
                  }
                >
                  <Show
                    when={
                      controller.modelId() &&
                      !controller
                        .modelOptions()
                        .some((item) => item.modelId === controller.modelId())
                    }
                  >
                    <option value={controller.modelId()}>
                      {controller.modelId()} · Not in the latest list
                    </option>
                  </Show>
                  <For each={controller.modelOptions()}>
                    {(option) => (
                      <option value={option.modelId}>{option.modelId}</option>
                    )}
                  </For>
                </select>
              </Show>
            </label>
            <div class="profile-editor-fields__actions profile-editor-fields__wide">
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={
                  disabled() ||
                  !props.agenticHostAvailable ||
                  !controller.modelProviderId()
                }
                onClick={() => void controller.discoverModelOptions()}
              >
                Load available models
              </button>
            </div>
          </Show>
        </div>
        <Show when={props.family === "sequential"}>
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={disabled() || !controller.agentProviderId()}
            onClick={() =>
              void controller.discoverSequentialOptions(
                controller.memoryMode() === "bound",
                props.createMode,
              )
            }
          >
            Load compatible models
          </button>
        </Show>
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
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={
              disabled() || !memoryReady() || !controller.agentProviderId()
            }
            onClick={() =>
              void controller.discoverSequentialOptions(
                controller.memoryMode() === "bound",
                props.createMode,
              )
            }
          >
            Load compatible capabilities
          </button>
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
          <label class="profile-editor-default">
            <input
              type="checkbox"
              checked={props.makeDefault}
              disabled={disabled()}
              onChange={(event) =>
                props.onMakeDefaultChange(event.currentTarget.checked)
              }
            />
            <span>
              <ProfileFieldLabel
                label="Use as the default"
                help="Used when a new run of this type has no profile selected. Defaults for other run types stay as they are."
              />
              <small>
                Default for{" "}
                {props.family === "model-only"
                  ? "Basic Inference"
                  : "Agent runs"}
                .
              </small>
            </span>
          </label>
        </Show>
        <p class="profile-wizard__hint">
          Saving a profile does not start an agent or grant new permissions.
        </p>
      </section>
    </ProfileWizard>
  );
}
function SequentialModelField(props: {
  readonly controller: SystemProfilesController;
  readonly disabled: boolean;
}) {
  const controller = props.controller;
  return (
    <label>
      <ProfileFieldLabel
        label="Inference model"
        help="The model used for reasoning and responses. Available models depend on your saved provider connection."
      />
      <Show
        when={(controller.sequentialOptions()?.modelOptions.length ?? 0) > 0}
        fallback={
          <input
            aria-label="Autonomous inference model"
            value={controller.modelId()}
            placeholder="Load compatible models"
            disabled
          />
        }
      >
        <select
          aria-label="Autonomous inference model"
          value={sequentialModelKey(
            controller.modelProviderId(),
            controller.modelId(),
          )}
          disabled={props.disabled}
          onChange={(event) => {
            const selected = controller
              .sequentialOptions()
              ?.modelOptions.find(
                (option) =>
                  sequentialModelKey(option.modelProviderId, option.modelId) ===
                  event.currentTarget.value,
              );
            controller.setModelProviderId(selected?.modelProviderId ?? "");
            controller.setModelId(selected?.modelId ?? "");
          }}
        >
          <For each={controller.sequentialOptions()?.modelOptions ?? []}>
            {(option) => {
              const provider = controller
                .agenticProviders()
                ?.modelProviders.find(
                  (candidate) =>
                    candidate.providerId === option.modelProviderId,
                );
              return (
                <option
                  value={sequentialModelKey(
                    option.modelProviderId,
                    option.modelId,
                  )}
                >
                  {provider === undefined
                    ? option.modelId
                    : `${providerDisplayName(
                        provider.providerId,
                        provider.providerPluginId,
                      )} · ${option.modelId}`}
                </option>
              );
            }}
          </For>
        </select>
      </Show>
    </label>
  );
}
function ComputerField(props: {
  readonly controller: SystemProfilesController;
  readonly disabled: boolean;
}) {
  const controller = props.controller;
  return (
    <label>
      <ProfileFieldLabel
        label="Computer resource"
        help="The computer provider and resource used for commands and files. Choose the resource you intend the agent to access."
      />
      <Show
        when={(controller.sequentialOptions()?.computerOptions.length ?? 0) > 0}
        fallback={
          <input
            aria-label="Computer resource"
            value={controller.computerSelectionId()}
            placeholder="Load compatible resources"
            disabled
          />
        }
      >
        <select
          aria-label="Computer resource"
          value={controller.computerSelectionId()}
          disabled={props.disabled}
          onChange={(event) =>
            controller.setComputerSelectionId(event.currentTarget.value)
          }
        >
          <option value="" disabled>
            Choose a computer resource
          </option>
          <For each={controller.sequentialOptions()?.computerOptions ?? []}>
            {(option) => (
              <option value={option.computerSelectionId}>
                {computerOptionLabel(option)}
              </option>
            )}
          </For>
        </select>
      </Show>
    </label>
  );
}
