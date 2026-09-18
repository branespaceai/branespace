import type { MemoryRebuildOperations } from "../../../../contracts/memory/memoryRebuild";
import type { PluginSettingsOperations } from "../../../../contracts/plugins/pluginSettings";
import type { ActivatedSettingsCatalog } from "../../../../contracts/plugins/pluginSystem";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { AgenticRunDefaultsSource } from "../../../../contracts/agents/agenticRunDefaults";
import { FunctionToolProfileDetailsNavigation } from "../functionTools/FunctionToolProfileDetailsNavigation";
import {
  SystemMemoryCollectionsPanel,
  type MemoryCollectionChoice,
} from "../../memory/SystemMemoryCollectionsPanel";
import { For, Show, createEffect, createMemo, createSignal } from "solid-js";

import {
  createSystemProfilesController,
  type SystemProfilesControllerProps,
} from "./systemProfilesController";
import { SystemProfileSecondaryPanels } from "./SystemProfileSecondaryPanels";
import { ProfileHelpTip } from "./SystemProfilePresentation";
import { SystemRunProfilesPanel, type RunProfile } from "../runs/SystemRunProfilesPanel";
import { UiLoadingIndicator, UiTooltip } from "../../../ui/UiPrimitives";
import {
  createFunctionToolProfilesController,
  type FunctionToolProfileServices,
} from "../functionTools/functionToolProfilesController";

export function SystemProfilesPanel(
  props: SystemProfilesControllerProps & {
    readonly functionTools?: FunctionToolProfileServices;
    readonly memoryRebuilds?: MemoryRebuildOperations;
    readonly pluginSettings?: PluginSettingsOperations;
    readonly settingsCatalog?: ActivatedSettingsCatalog;
    readonly profileDetailsRequest?: FunctionToolProfileDetailsNavigationRequest;
    readonly onProfileDetailsClose?: () => void;
    readonly agenticRunDefaults?: AgenticRunDefaultsSource;
    readonly onOpenAgenticSettings?: () => void;
  },
) {
  const controller = createSystemProfilesController(props);
  const [inspectingSavedRequest, setInspectingSavedRequest] = createSignal<number>();
  createEffect(() => {
    if (props.profileDetailsRequest) controller.setAgenda("run");
  });
  const functionProfiles = createFunctionToolProfilesController({
    get operations() {
      return props.functionTools?.profiles;
    },
    onChanged: () => props.onRunProfilesChanged?.(),
  });
  const runProfiles = createMemo<readonly RunProfile[]>(() => {
    const modelOnly = (controller.compositionPresets()?.presets ?? []).map(
      (preset): RunProfile => ({
        family: "model-only",
        preset,
        isDefault:
          controller.compositionPresets()?.defaultPresetId === preset.presetId,
      }),
    );
    const agents = new Map<string, RunProfile>();
    for (const preset of controller.sequentialPresets()?.presets ?? []) {
      agents.set(preset.presetId, {
        family: "sequential",
        preset,
        isDefault:
          controller.sequentialPresets()?.defaultPresetId === preset.presetId,
      });
    }
    // An in-place upgrade moves the same Agent ID between these lists. Its tool
    // document supersedes a cached workspace document during separate refreshes.
    for (const preset of functionProfiles.presets()) {
      agents.set(preset.presetId, {
        family: "function-tools",
        preset,
        isDefault:
          controller.sequentialPresets()?.defaultPresetId === preset.presetId,
      });
    }
    return [...modelOnly, ...agents.values()].sort((left, right) => {
      if (left.isDefault !== right.isDefault) return left.isDefault ? -1 : 1;
      return left.preset.displayName.localeCompare(right.preset.displayName);
    });
  });
  const collections = createMemo(() => {
    const values = new Map<string, MemoryCollectionChoice>();
    const providers =
      controller.agenticProviders()?.memoryRevectorizeProviders ?? [];
    for (const item of runProfiles()) {
      if (item.family === "model-only") continue;
      const profile = item.preset;
      if (
        profile.memoryMode !== "bound" ||
        !profile.memoryScopeId ||
        !profile.memoryPluginId
      )
        continue;
      const matches = providers.filter(
        (value) => value.providerPluginId === profile.memoryPluginId,
      );
      if (matches.length !== 1) continue;
      const providerId = matches[0]!.providerId;
      const key = JSON.stringify([providerId, profile.memoryScopeId]);
      const existing = values.get(key);
      values.set(key, {
        providerId,
        pluginId: profile.memoryPluginId,
        scopeId: profile.memoryScopeId,
        profileNames: [...(existing?.profileNames ?? []), profile.displayName],
      });
    }
    return [...values.values()];
  });
  const [toolbarActionMount, setToolbarActionMount] =
    createSignal<HTMLDivElement>();
  const {
    agenda,
    busyPresetId,
    compositionPresets,
    embeddingPresets,
    providersLoading,
    refreshPresets,
    refreshProviders,
    presetsLoading,
    sequentialPresets,
    setAgenda,
  } = controller;

  const runProfileCount = () =>
    presetsLoading() &&
    compositionPresets() === undefined &&
    sequentialPresets() === undefined
      ? "…"
      : runProfiles().length + (functionProfiles.nextAfter() ? "+" : "");
  const embeddingProfileCount = () =>
    presetsLoading() && embeddingPresets() === undefined
      ? "…"
      : (embeddingPresets()?.presets.length ?? 0);
  const contractProfileCount = () =>
    props.loading && props.profiles === undefined
      ? "…"
      : (props.profiles?.profiles.length ?? 0);
  const loadingLabel = () =>
    runProfileCreatePending(busyPresetId())
      ? undefined
      : profileLoadingLabel(
          props.loading,
          providersLoading(),
          presetsLoading(),
        );

  function selectAgenda(value: string) {
    if (
      value === "run" ||
      value === "embedding" ||
      value === "contracts" ||
      value === "memory"
    ) {
      setAgenda(value);
    }
  }

  return (
    <div class="profiles-agenda" aria-busy={loadingLabel() !== undefined}>
      <FunctionToolProfileDetailsNavigation
        request={props.profileDetailsRequest?.id === inspectingSavedRequest() ? undefined : props.profileDetailsRequest}
        operations={props.functionTools?.profiles}
        services={props.functionTools}
        providers={controller.agenticProviders()}
        memoryManagement={{
          collections: collections(), operations: props.memoryRebuilds,
          settings: props.pluginSettings, settingsCatalog: props.settingsCatalog,
          embeddingProfiles: embeddingPresets()?.presets ?? [],
        }}
        onSaved={(profile) => {
          functionProfiles.saved(profile);
          void controller.refreshPresets();
        }}
        onInspectSaved={() => {
          setInspectingSavedRequest(props.profileDetailsRequest?.id);
          functionProfiles.inspectUncertainSave();
        }}
        grants={props.functionTools?.grants}
        agenticRunDefaults={props.agenticRunDefaults}
        onOpenAgenticSettings={props.onOpenAgenticSettings}
        defaultPresetId={controller.sequentialPresets()?.defaultPresetId}
        onClose={() => props.onProfileDetailsClose?.()}
      />
      <div class="profile-agenda-toolbar">
        <div class="profile-agenda-toolbar__primary">
          <select
            class="profile-agenda-select"
            aria-label="Profile category"
            value={agenda()}
            onChange={(event) => selectAgenda(event.currentTarget.value)}
          >
            <option value="run">Run profiles · {runProfileCount()}</option>
            <option value="embedding">
              Embedding profiles · {embeddingProfileCount()}
            </option>
            <option value="memory">
              Memory collections · {collections().length}
            </option>
            <option value="contracts">
              Capability contracts · {contractProfileCount()}
            </option>
          </select>
          <div
            class="profile-agenda-toolbar__category-actions"
            ref={setToolbarActionMount}
          />
        </div>
        <div class="profile-agenda-toolbar__actions">
          <ProfileHelpTip
            ariaLabel="About profiles"
            label="Profiles save exact provider and tool choices. Core checks their availability and permissions before each Run."
          />
          <UiTooltip label="Reload profile providers and presets from Core">
            {(descriptionId) => (
              <button
                class="profile-icon-action"
                type="button"
                aria-label="Refresh profiles"
                aria-describedby={descriptionId}
                disabled={
                  loadingLabel() !== undefined || busyPresetId() !== undefined
                }
                onClick={() => {
                  void refreshProviders();
                  void refreshPresets();
                  void functionProfiles.refresh();
                }}
              >
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
                </svg>
              </button>
            )}
          </UiTooltip>
        </div>
      </div>

      <Show when={loadingLabel()}>
        {(label) => (
          <UiLoadingIndicator
            class="system-empty"
            label={label()}
            variant="linear"
          />
        )}
      </Show>

      <datalist id="memory-collection-names">
        <option value="default" />
        <For
          each={[...new Set(collections().map((item) => item.scopeId))].filter(
            (name) => name !== "default",
          )}
        >
          {(name) => <option value={name} />}
        </For>
      </datalist>
      <Show when={agenda() === "memory"}>
        <SystemMemoryCollectionsPanel
          collections={collections()}
          operations={props.memoryRebuilds}
          settings={props.pluginSettings}
          settingsCatalog={props.settingsCatalog}
          embeddingProfiles={embeddingPresets()?.presets ?? []}
          onChanged={props.onRunProfilesChanged}
        />
      </Show>
      <Show when={agenda() === "run"}>
        <SystemRunProfilesPanel
          {...props}
          controller={controller}
          functionProfiles={functionProfiles}
          runProfiles={runProfiles()}
          toolbarActionMount={toolbarActionMount}
          memoryManagement={{
            collections: collections(),
            operations: props.memoryRebuilds,
            settings: props.pluginSettings,
            settingsCatalog: props.settingsCatalog,
            embeddingProfiles: embeddingPresets()?.presets ?? [],
          }}
        />
      </Show>

      <SystemProfileSecondaryPanels
        {...props}
        controller={controller}
        toolbarActionMount={toolbarActionMount}
      />
    </div>
  );
}

function profileLoadingLabel(
  systemLoading: boolean,
  providersLoading: boolean,
  presetsLoading: boolean,
): string | undefined {
  if (systemLoading || providersLoading || presetsLoading) {
    return "Loading profile catalogs from Core…";
  }
  return undefined;
}

function runProfileCreatePending(busyPresetId: string | undefined): boolean {
  return (
    busyPresetId === "composition-create" ||
    busyPresetId === "sequential-create"
  );
}
