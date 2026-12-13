import type { RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import type { RoutingProfileNavigationRequest } from "../../../../contracts/routing/profileNavigation";
import type { ProfileRunType } from "../configuration/ProfileWizard";
import { createRoutingProfiles } from "../routing/RoutingProfiles";
import { Tabs } from "@brane-uikit";
import type { AgentDebuggerOperations } from "../../../../contracts/agents/agentDebugger";
import type { MemoryCollectionNavigationTarget, MemoryRebuildOperations } from "../../../../contracts/memory/memoryRebuild";
import type { OperationalFailureOperations } from "../../../../bridge/operational/types";
import type { PluginSettingsOperations } from "../../../../contracts/plugins/pluginSettings";
import type { ActivatedSettingsCatalog, PluginInventory } from "../../../../contracts/plugins/pluginSystem";
import { localPluginUpdates } from "../../composition/pluginUpdateBatch";
import type { FunctionToolCatalogReadinessError } from "../../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { RunControlsOperations, RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import { FunctionToolProfileDetailsNavigation } from "../functionTools/FunctionToolProfileDetailsNavigation";
import {
  SystemMemoryCollectionsPanel,
  type MemoryCollectionChoice,
} from "../../memory/SystemMemoryCollectionsPanel";
import { Show, createEffect, createMemo, createSignal, on, untrack } from "solid-js";

import {
  createSystemProfilesController,
  type SystemProfilesControllerProps,
} from "./systemProfilesController";
import { SystemProfileSecondaryPanels } from "./SystemProfileSecondaryPanels";
import { ProfileHelpTip } from "./SystemProfilePresentation";
import { SystemRunProfilesPanel, type RunProfile, type RunProfileDetailsRequest, type SetupProfileRequest } from "../runs/SystemRunProfilesPanel";
import { ProfileIconAction, ProfileTextField } from "../configuration/ProfileControls";
import {
  createFunctionToolProfilesController,
  type FunctionToolProfileServices,
} from "../functionTools/functionToolProfilesController";

export type { SetupProfileRequest } from "../runs/SystemRunProfilesPanel";

export function SystemProfilesPanel(
  props: SystemProfilesControllerProps & {
    readonly pluginInventory?: PluginInventory;
    readonly onOpenPlugin?: (pluginId: string) => void;
    readonly functionTools?: FunctionToolProfileServices;
    readonly routingProfiles?: RoutingProfileOperations;
    readonly routingDetailsRequest?: RoutingProfileNavigationRequest;
    readonly setupProfileRequest?: SetupProfileRequest;
    readonly onSetupProfileClose?: () => void;
    readonly onOpenModuleSettings?: (pluginId: string) => void;
    readonly agentDebugger?: AgentDebuggerOperations;
    readonly memoryRebuilds?: MemoryRebuildOperations;
    readonly operationalFailures?: OperationalFailureOperations;
    readonly pluginSettings?: PluginSettingsOperations;
    readonly settingsCatalog?: ActivatedSettingsCatalog;
    readonly profileDetailsRequest?: FunctionToolProfileDetailsNavigationRequest;
    readonly onProfileDetailsClose?: () => void;
    readonly runControls?: RunRequestControlsSource;
    readonly runControlOperations?: RunControlsOperations;
    readonly categoryRequest?: { readonly id?: number; readonly category: "run" | "contracts" | "memory" };
    readonly memoryCollectionRequest?: { readonly id: number; readonly target: MemoryCollectionNavigationTarget };
    readonly onOpenRunControls?: () => void;
    readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void;
    readonly refreshRevision?: number;
  },
) {
  const controller = createSystemProfilesController(props);
  const providerUpdates = createMemo(() => localPluginUpdates(props.pluginInventory).filter(
    plugin => plugin.enabled && plugin.installedReleaseActivated && !plugin.activated && !plugin.runtimeLoaded,
  ));
  function providerUpdateFor(preset: RunProfile["preset"]) {
    if (preset.availability === "available" || ("status" in preset && preset.status === "deleted")) return;
    const selected = [preset.modelProviderPluginId, preset.agentProviderPluginId, preset.compactionProviderPluginId];
    if ("memoryMode" in preset) {
      if (preset.memoryMode === "bound") selected.push(preset.memoryPluginId);
      selected.push(preset.imageGenerationProviderPluginId, preset.webSearchProviderPluginId);
    }
    return providerUpdates().find(plugin => selected.includes(plugin.pluginId));
  }
  const [query, setQuery] = createSignal("");
  const [inspectingSavedRequest, setInspectingSavedRequest] = createSignal<number>();
  const pendingDetails = () => props.profileDetailsRequest?.id === inspectingSavedRequest() ? undefined : props.profileDetailsRequest;
  createEffect(() => {
    if (props.profileDetailsRequest || props.setupProfileRequest) controller.setAgenda("run");
  });
  createEffect(() => {
    const request = props.categoryRequest;
    if (request) {
      controller.setAgenda(request.category);
      if (request.category === "run") setQuery("");
    }
  });
  const functionProfiles = createFunctionToolProfilesController({
    get operations() {
      return props.functionTools?.profiles;
    },
    onChanged: () => props.onRunProfilesChanged?.(),
  });
  const [routingCreateRequest, setRoutingCreateRequest] = createSignal<{ id: number; family: Exclude<ProfileRunType, "routing">; name: string }>();
  const [destinationRequest, setDestinationRequest] = createSignal<RunProfileDetailsRequest>();
  const routingRequest = createMemo<RoutingProfileNavigationRequest | undefined>(() => {
    const setup = props.setupProfileRequest;
    return setup?.family === "profile.routing.preset.v1"
      ? { id: setup.id, target: { profileId: setup.profileId, expectedRevision: setup.expectedRevision } }
      : props.routingDetailsRequest;
  });
  createEffect(on(routingRequest, () => setDestinationRequest(undefined)));
  let routingRequestId = 0;
  const routing = createRoutingProfiles({
    get profileReasoning() { return props.operations?.profileReasoning; },
    get operations() { return props.routingProfiles; }, get query() { return query(); },
    get request() { return routingRequest(); },
    get requestMode() { return props.setupProfileRequest?.family === "profile.routing.preset.v1" ? props.setupProfileRequest.mode : undefined; },
    onNavigationClose: () => props.setupProfileRequest?.family === "profile.routing.preset.v1" ? props.onSetupProfileClose?.() : props.onProfileDetailsClose?.(), onChanged: props.onRunProfilesChanged,
    onOpenModuleSettings: props.onOpenModuleSettings,
    onOpenDestination: (candidate, onAccessReview, initialStep) => setDestinationRequest({ id: ++routingRequestId, candidate, onAccessReview, initialStep }),
    onSelectFamily: (family, name) => setRoutingCreateRequest({ id: ++routingRequestId, family, name }),
  });
  createEffect(() => { if (props.routingDetailsRequest) controller.setAgenda("run"); });
  let previousRefreshRevision = props.refreshRevision ?? 0;
  createEffect(() => {
    const revision = props.refreshRevision ?? 0;
    if (revision === previousRefreshRevision) return;
    previousRefreshRevision = revision;
    untrack(() => {
      void controller.refreshProviders();
      void controller.refreshPresets();
      void functionProfiles.refresh();
      void routing.controller.refresh();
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
    const requested = props.memoryCollectionRequest?.target;
    if (requested?.providerId && requested.scopeId) {
      const requestedKey = JSON.stringify([requested.providerId, requested.scopeId]);
      if (!values.has(requestedKey)) {
        values.set(requestedKey, {
          providerId: requested.providerId,
          pluginId: requested.pluginId,
          scopeId: requested.scopeId,
          profileNames: [],
        });
      }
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
       onClick={() => { void refreshProviders(); void refreshPresets(); void functionProfiles.refresh(); void routing.controller.refresh(); }} />
    </>
   );

  return (
    <Tabs class="br-tabs profiles-agenda" value={agenda()} onChange={selectAgenda} aria-busy={loadingLabel() !== undefined}>
      <FunctionToolProfileDetailsNavigation
        providerUpdateFor={providerUpdateFor}
        request={pendingDetails()}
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
        onReviewFinished={props.onRunProfilesChanged}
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
           collectionRequest={props.memoryCollectionRequest}
           operations={props.memoryRebuilds}
           operationalFailures={props.operationalFailures}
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
          providerUpdateFor={providerUpdateFor}
          controller={controller}
          additionalRows={routing.rows} additionalCount={routing.count()} additionalTotal={routing.total()}
          onCreateRouter={name => routing.create(name)} createRequest={routingCreateRequest()} detailsRequest={destinationRequest()}
          onDetailsClose={changed => { setDestinationRequest(undefined); routing.destinationReturned(changed); }}
          functionProfiles={functionProfiles}
          externalReviewOpen={!!props.profileDetailsRequest && inspectingSavedRequest() !== props.profileDetailsRequest.id}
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
        {routing.dialogs()}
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
