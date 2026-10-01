import { Tabs } from "@brane-uikit";
import type { AgentDebuggerOperations } from "../../../../contracts/agents/agentDebugger";
import type { MemoryRebuildOperations } from "../../../../contracts/memory/memoryRebuild";
import type { PluginSettingsOperations } from "../../../../contracts/plugins/pluginSettings";
import type { ActivatedSettingsCatalog } from "../../../../contracts/plugins/pluginSystem";
import type { FunctionToolCatalogReadinessError } from "../../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { RunControlsOperations, RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import { FunctionToolProfileDetailsNavigation } from "../functionTools/FunctionToolProfileDetailsNavigation";
import {
  SystemMemoryCollectionsPanel,
  type MemoryCollectionChoice,
} from "../../memory/SystemMemoryCollectionsPanel";
import { Show, createEffect, createMemo, createSignal, untrack } from "solid-js";

import {
  createSystemProfilesController,
  type SystemProfilesControllerProps,
} from "./systemProfilesController";
import { SystemProfileSecondaryPanels } from "./SystemProfileSecondaryPanels";
import { ProfileHelpTip } from "./SystemProfilePresentation";
import { SystemRunProfilesPanel, type RunProfile } from "../runs/SystemRunProfilesPanel";
import { ProfileIconAction, ProfileTextField } from "../configuration/ProfileControls";
import {
  createFunctionToolProfilesController,
  type FunctionToolProfileServices,
} from "../functionTools/functionToolProfilesController";

export function SystemProfilesPanel(
  props: SystemProfilesControllerProps & {
    readonly functionTools?: FunctionToolProfileServices;
    readonly agentDebugger?: AgentDebuggerOperations;
    readonly memoryRebuilds?: MemoryRebuildOperations;
    readonly pluginSettings?: PluginSettingsOperations;
    readonly settingsCatalog?: ActivatedSettingsCatalog;
    readonly profileDetailsRequest?: FunctionToolProfileDetailsNavigationRequest;
    readonly onProfileDetailsClose?: () => void;
    readonly runControls?: RunRequestControlsSource;
    readonly runControlOperations?: RunControlsOperations;
    readonly capabilityContractsRequest?: number;
    readonly onOpenRunControls?: () => void;
    readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void;
    readonly refreshRevision?: number;
  },
) {
  const controller = createSystemProfilesController(props);
  const [query, setQuery] = createSignal("");
  const [inspectingSavedRequest, setInspectingSavedRequest] = createSignal<number>();
  createEffect(() => {
    if (props.profileDetailsRequest) controller.setAgenda("run");
  });
  createEffect(() => { if (props.capabilityContractsRequest !== undefined) controller.setAgenda("contracts"); });
  const functionProfiles = createFunctionToolProfilesController({
    get operations() {
      return props.functionTools?.profiles;
    },
    onChanged: () => props.onRunProfilesChanged?.(),
  });
  let previousRefreshRevision = props.refreshRevision ?? 0;
  createEffect(() => {
    const revision = props.refreshRevision ?? 0;
    if (revision === previousRefreshRevision) return;
    previousRefreshRevision = revision;
    untrack(() => {
      void controller.refreshProviders();
      void controller.refreshPresets();
      void functionProfiles.refresh();
    });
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
    embeddingPresets,
    providersLoading,
    refreshPresets,
    refreshProviders,
    presetsLoading,
    setAgenda,
  } = controller;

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

  const agendaActions = () => (
    <>
      <ProfileHelpTip ariaLabel="About profiles"
       label="Profiles save your model, Memory and tool choices. Choose a default for each run type, or select another profile in a conversation. Saving a profile does not authorize a run." />
      <ProfileIconAction icon="reset" label="Refresh profiles" tooltip="Refresh saved profiles and available providers"
       busy={loadingLabel() !== undefined || functionProfiles.loading()}
       disabled={loadingLabel() !== undefined || busyPresetId() !== undefined || functionProfiles.busy()}
       onClick={() => { void refreshProviders(); void refreshPresets(); void functionProfiles.refresh(); }} />
    </>
   );

  return (
    <Tabs class="br-tabs profiles-agenda" value={agenda()} onChange={selectAgenda} aria-busy={loadingLabel() !== undefined}>
      <FunctionToolProfileDetailsNavigation
        request={props.profileDetailsRequest?.id === inspectingSavedRequest() ? undefined : props.profileDetailsRequest}
        operations={props.functionTools?.profiles}
        services={props.functionTools}
        nativeToolOperations={props.operations}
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
        runControls={props.runControls}
        onOpenRunControls={props.onOpenRunControls}
        onOpenConnectionTools={props.onOpenConnectionTools}
        defaultPresetId={controller.sequentialPresets()?.defaultPresetId}
        onClose={() => props.onProfileDetailsClose?.()}
      />
      <Tabs.List class="br-tab-list" aria-label="Profile category">
        <Tabs.Trigger class="br-tab" value="run">Run profiles</Tabs.Trigger>
        <Tabs.Trigger class="br-tab" value="embedding">Embedding profiles</Tabs.Trigger>
        <Tabs.Trigger class="br-tab" value="memory">Memory collections</Tabs.Trigger>
        <Tabs.Trigger class="br-tab" value="contracts">Capability contracts</Tabs.Trigger>
        <Tabs.Indicator class="br-tab-indicator" />
      </Tabs.List>
        <Show when={agenda() !== "memory"}>
          <div class="profile-agenda-toolbar">
            <div class="profile-agenda-toolbar__primary">
              <ProfileTextField label="Search profiles" search value={query()} onChange={setQuery}
               placeholder={agenda() === "contracts" ? "Search capability contracts…" : "Search profiles…"} />
              <div class="profile-agenda-toolbar__category-actions" ref={setToolbarActionMount} />
            </div>
            <div class="profile-agenda-toolbar__actions">
              {agendaActions()}
            </div>
          </div>
        </Show>

        <Tabs.Content class="profile-category" value="memory">
          <SystemMemoryCollectionsPanel
           collections={collections()}
           operations={props.memoryRebuilds}
           settings={props.pluginSettings}
           settingsCatalog={props.settingsCatalog}
           embeddingProfiles={embeddingPresets()?.presets ?? []}
           onChanged={props.onRunProfilesChanged}
           headerActions={agendaActions}
          />
        </Tabs.Content>
      <Tabs.Content class="profile-category" value="run">
        <SystemRunProfilesPanel
          {...props}
          controller={controller}
          functionProfiles={functionProfiles}
          runProfiles={runProfiles()}
          query={query()}
          toolbarActionMount={toolbarActionMount}
          memoryManagement={{
            collections: collections(),
            operations: props.memoryRebuilds,
            settings: props.pluginSettings,
            settingsCatalog: props.settingsCatalog,
            embeddingProfiles: embeddingPresets()?.presets ?? [],
          }}
        />
      </Tabs.Content>

      <SystemProfileSecondaryPanels
        {...props}
        controller={controller}
        toolbarActionMount={toolbarActionMount}
        query={query()}
      />
    </Tabs>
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
