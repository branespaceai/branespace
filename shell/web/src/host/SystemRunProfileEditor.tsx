import { For, Show } from "solid-js";

import type { SystemProfilesController } from "./systemProfilesController";
import {
  computerOptionLabel,
  providerDisplayName,
  providerOptionLabel,
  sequentialModelKey,
} from "./SystemProfilePresentation";
import type { RunFamily } from "./SystemRunProfilesPanel";
import { UiLoadingIndicator } from "./UiPrimitives";

export function SystemRunProfileEditor(props: {
  readonly family: RunFamily;
  readonly createMode: boolean;
  readonly makeDefault: boolean;
  readonly operationsAvailable: boolean;
  readonly agenticHostAvailable: boolean;
  readonly controller: SystemProfilesController;
  readonly onFamilyChange: (family: RunFamily) => void;
  readonly onFunctionTools?: () => void;
  readonly onMakeDefaultChange: (makeDefault: boolean) => void;
  readonly onCancel: () => void;
  readonly onSubmit: () => void;
}) {
  const controller = props.controller;
  const disabled = () =>
    !props.operationsAvailable ||
    controller.providersLoading() ||
    controller.presetsLoading() ||
    controller.busyPresetId() !== undefined;
  const loadingLabel = () => {
    if (controller.busyPresetId() === "composition-create") {
      return "Creating quick single-step profile…";
    }
    if (controller.busyPresetId() === "sequential-create") {
      return "Creating autonomous workspace profile…";
    }
    if (controller.busyPresetId() === "composition-options") {
      return "Fetching available inference models…";
    }
    if (controller.busyPresetId() === "sequential-options") {
      return "Loading compatible Agent, model, Memory, and computer options…";
    }
    return undefined;
  };

  return (
    <form
      class="profile-editor-form"
      aria-busy={loadingLabel() !== undefined}
      onSubmit={(event) => {
        event.preventDefault();
        props.onSubmit();
      }}
    >
      <Show when={loadingLabel()}>
        {(label) => (
          <UiLoadingIndicator
            class="system-empty"
            label={label()}
            variant="linear"
          />
        )}
      </Show>
      <div class="profile-editor-fields profile-editor-fields--identity">
        <label class="profile-editor-fields__wide">
          <span>Profile name</span>
          <input
            aria-label="Profile name"
            value={controller.compositionDisplayName()}
            placeholder={
              props.family === "model-only"
                ? "e.g. Fast OpenAI research"
                : "e.g. Autonomous local workspace"
            }
            disabled={disabled()}
            onInput={(event) =>
              controller.setCompositionDisplayName(event.currentTarget.value)
            }
          />
        </label>
      </div>

      <Show when={props.createMode}>
        <fieldset class="profile-family-picker">
          <legend>Profile family</legend>
          <label classList={{ "is-selected": props.family === "model-only" }}>
            <input
              type="radio"
              name="run-profile-family"
              value="model-only"
              checked={props.family === "model-only"}
              onChange={() => props.onFamilyChange("model-only")}
            />
            <span>
              <strong>Quick single-step</strong>
              <small>Agent engine + inference model</small>
            </span>
          </label>
          <label classList={{ "is-selected": props.family === "sequential" }}>
            <input
              type="radio"
              name="run-profile-family"
              value="sequential"
              checked={props.family === "sequential"}
              onChange={() => props.onFamilyChange("sequential")}
            />
            <span>
              <strong>Autonomous workspace</strong>
              <small>Agent + model + Memory + computer</small>
            </span>
          </label>
          <Show when={props.onFunctionTools}>
            <label>
              <input
                type="radio"
                name="run-profile-family"
                value="function-tools"
                checked={false}
                onChange={props.onFunctionTools}
              />
              <span>
                <strong>Agent with tools</strong>
                <small>Explicit typed integrations and MCP tools</small>
              </span>
            </label>
          </Show>
        </fieldset>
      </Show>

      <div class="profile-editor-fields">
        <label>
          <span>Agent engine</span>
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
            <SequentialFields
              controller={controller}
              disabled={disabled()}
              allowDefaultComputerSelection={props.createMode}
            />
          }
        >
          <label>
            <span>Inference provider</span>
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
            <span>Inference model</span>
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

      <Show when={props.createMode}>
        <label class="profile-editor-default">
          <input
            type="checkbox"
            checked={props.makeDefault}
            onChange={(event) =>
              props.onMakeDefaultChange(event.currentTarget.checked)
            }
          />
          <span>
            <strong>
              Make this the {familyDefaultLabel(props.family).toLowerCase()}
            </strong>
            <small>This changes only this profile family's default.</small>
          </span>
        </label>
      </Show>

      <div class="profile-subdialog__actions">
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={controller.busyPresetId() !== undefined}
          onClick={props.onCancel}
        >
          Cancel
        </button>
        <button
          class="system-action"
          type="submit"
          disabled={
            !editorReady(props.family, controller) ||
            controller.busyPresetId() !== undefined
          }
        >
          {props.createMode ? "Create profile" : "Save changes"}
        </button>
      </div>
    </form>
  );
}

function SequentialFields(props: {
  readonly controller: SystemProfilesController;
  readonly disabled: boolean;
  readonly allowDefaultComputerSelection: boolean;
}) {
  const controller = props.controller;
  return (
    <>
      <label>
        <span>Inference model</span>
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
                    sequentialModelKey(
                      option.modelProviderId,
                      option.modelId,
                    ) === event.currentTarget.value,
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
      <fieldset class="profile-memory-choice">
        <legend>Memory</legend>
        <label>
          <input
            type="radio"
            name="profile-memory-mode"
            checked={controller.memoryMode() === "disabled"}
            disabled={props.disabled}
            onChange={() => controller.setMemoryMode("disabled")}
          />
          Off
        </label>
        <label>
          <input
            type="radio"
            name="profile-memory-mode"
            checked={controller.memoryMode() === "bound"}
            disabled={
              props.disabled ||
              (controller.agenticProviders()?.memoryRecallProviders.length ??
                0) === 0
            }
            onChange={() => controller.setMemoryMode("bound")}
          />
          Bound
        </label>
      </fieldset>
      <Show when={controller.memoryMode() === "bound"}>
        <label>
          <span>Memory provider</span>
          <select
            aria-label="Memory provider"
            value={controller.memoryRecallProviderId()}
            disabled={props.disabled}
            onChange={(event) => {
              const recall = controller
                .agenticProviders()
                ?.memoryRecallProviders.find(
                  (provider) =>
                    provider.providerId === event.currentTarget.value,
                );
              controller.setMemoryRecallProviderId(recall?.providerId ?? "");
              const observe = controller
                .agenticProviders()
                ?.memoryObserveProviders.find(
                  (provider) =>
                    provider.providerPluginId === recall?.providerPluginId,
                );
              controller.setMemoryObserveProviderId(observe?.providerId ?? "");
              controller.setSequentialOptions(undefined);
            }}
          >
            <For
              each={controller.agenticProviders()?.memoryRecallProviders ?? []}
            >
              {(provider) => (
                <option value={provider.providerId}>
                  {providerOptionLabel(
                    provider,
                    controller.agenticProviders()?.memoryRecallProviders ?? [],
                  )}
                </option>
              )}
            </For>
          </select>
        </label>
        <label>
          <span>Memory scope</span>
          <input
            aria-label="Memory scope"
            value={controller.memoryScopeId()}
            placeholder="e.g. personal-research"
            disabled={props.disabled}
            onInput={(event) => {
              controller.setMemoryScopeId(event.currentTarget.value);
              controller.setSequentialOptions(undefined);
            }}
          />
        </label>
      </Show>
      <label>
        <span>Computer resource</span>
        <Show
          when={
            (controller.sequentialOptions()?.computerOptions.length ?? 0) > 0
          }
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
      <div class="profile-editor-fields__actions profile-editor-fields__wide">
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={
            props.disabled ||
            !controller.agentProviderId() ||
            (controller.memoryMode() === "bound" &&
              (!controller.memoryRecallProviderId() ||
                !controller.memoryObserveProviderId() ||
                !controller.memoryScopeId().trim()))
          }
          onClick={() =>
            void controller.discoverSequentialOptions(
              controller.memoryMode() === "bound",
              props.allowDefaultComputerSelection,
            )
          }
        >
          Load compatible capabilities
        </button>
      </div>
    </>
  );
}

function editorReady(
  family: RunFamily,
  controller: SystemProfilesController,
): boolean {
  if (
    !controller.compositionDisplayName().trim() ||
    !controller.agentProviderId() ||
    !controller.modelProviderId() ||
    !controller.modelId().trim()
  ) {
    return false;
  }
  if (family === "model-only") return true;
  if (!controller.computerSelectionId()) return false;
  return (
    controller.memoryMode() === "disabled" ||
    (!!controller.memoryRecallProviderId() &&
      !!controller.memoryObserveProviderId() &&
      !!controller.memoryScopeId().trim())
  );
}

function familyDefaultLabel(family: RunFamily): string {
  return family === "model-only"
    ? "Default for quick runs"
    : "Default for autonomous runs";
}
