import { ProfileDetails, profileStatus, familyLabel, familyDefaultLabel } from "./RunProfileDetails";
import { createToolProfileAvailability, type ToolProfileAccess } from "./toolProfileAvailability";
export { ProfileDetails, familyLabel, familyDefaultLabel } from "./RunProfileDetails";
import { Badge, Button } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack, type JSX } from "solid-js";
import { Portal } from "solid-js/web";

import type {
  CompositionPreset,
  SequentialCompositionPreset,
} from "../../../../contracts/onboarding/onboarding";
import type {
  SystemProfilesController,
  SystemProfilesControllerProps,
} from "../catalog/systemProfilesController";
import {
  ProfileError,
  ProfileDialog,
  providerDisplayName,
} from "../catalog/SystemProfilePresentation";
import { ProfileIconAction } from "../configuration/ProfileControls";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";
import { SystemRunProfileEditor } from "./SystemRunProfileEditor";
import type { NativeToolBindings } from "../nativeTools/NativeToolFields";
import { UiAlert, UiAsyncButton, UiTooltip } from "../../../ui/UiPrimitives";
import type {
  FunctionToolProfile,
  AgentToolSelection,
} from "../../../../contracts/functionTools/functionTools";
import { withDeadline } from "../../../../composition/lifecycle";
import type { RemoteTarget } from "../../../../contracts/connections/remoteTools";
import type { FunctionToolCatalogReadinessError } from "../../../../contracts/functionTools/functionToolGrants";
import type {
  FunctionToolProfileServices,
  FunctionToolProfilesController,
} from "../functionTools/functionToolProfilesController";
import { FunctionToolProfileEditor } from "../functionTools/FunctionToolProfileEditor";
import type { ProfileMemoryManagement } from "../configuration/ProfileMemoryFields";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { AgentDebuggerOperations } from "../../../../contracts/agents/agentDebugger";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import { AgentDebuggerDialog } from "../debugger/AgentDebuggerDialog";

import type { RoutingCandidate, RoutingTargetFamily } from "../../../../contracts/routing/routingProfiles";
import type { ProfileRunType } from "../configuration/ProfileWizard";

export type RunFamily = "model-only" | "sequential";
type RunProfileFamily = RunFamily | "function-tools";

export type RunProfile =
  | {
      readonly family: "function-tools";
      readonly preset: FunctionToolProfile;
      readonly isDefault: boolean;
    }
  | {
      readonly family: "model-only";
      readonly preset: CompositionPreset;
      readonly isDefault: boolean;
    }
  | {
      readonly family: "sequential";
      readonly preset: SequentialCompositionPreset;
      readonly isDefault: boolean;
    };

type EditorState =
  | { readonly mode: "create"; readonly family: RunProfileFamily }
  | { readonly mode: "edit"; readonly profile: RunProfile; readonly initialStep?: "tools" };

export interface SetupProfileRequest {
  readonly id: string;
  readonly profileId: string;
  readonly expectedRevision: string;
  readonly family: RoutingTargetFamily | "profile.routing.preset.v1";
  readonly mode: "edit" | "permissions";
  readonly initialStep?: "tools";
  readonly toolConnection?: RemoteTarget;
}

export interface RunProfileDetailsRequest {
  readonly id: number;
  readonly candidate: RoutingCandidate;
  readonly initialStep?: "tools";
  readonly onAccessReview: (review: ProfileAccessReview) => void;
}

interface SystemRunProfilesPanelProps extends SystemProfilesControllerProps {
  readonly providerUpdateFor: (preset: RunProfile["preset"]) => PluginLifecycleProjection | undefined;
  readonly onOpenPlugin?: (pluginId: string) => void;
  readonly runProfiles: readonly RunProfile[];
  readonly additionalRows?: () => JSX.Element;
  readonly additionalCount?: number;
  readonly additionalTotal?: number;
  readonly onCreateRouter?: (name: string) => void;
  readonly createRequest?: { readonly id: number; readonly family: Exclude<ProfileRunType, "routing">; readonly name: string };
  readonly detailsRequest?: RunProfileDetailsRequest;
  readonly externalReviewOpen?: boolean;
  readonly setupProfileRequest?: SetupProfileRequest;
  readonly onSetupProfileClose?: () => void;
  readonly onDetailsClose?: (profileChanged?: boolean) => void;
  readonly query?: string;
  readonly functionTools?: FunctionToolProfileServices;
  readonly agentDebugger?: AgentDebuggerOperations;
  readonly functionProfiles: FunctionToolProfilesController;
  readonly controller: SystemProfilesController;
  readonly toolbarActionMount: () => HTMLDivElement | undefined;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenRunControls?: () => void;
  readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void;
}

export function SystemRunProfilesPanel(props: SystemRunProfilesPanelProps) {
  const controller = props.controller;
  const [editor, setEditor] = createSignal<EditorState>();
  const [detailsProfile, setDetailsProfile] = createSignal<RunProfile>();
  const [deleteProfile, setDeleteProfile] = createSignal<RunProfile>();
  const [debugProfile, setDebugProfile] = createSignal<RunProfile>();
  const [makeDefault, setMakeDefault] = createSignal(true);
  const [functionEditorBusy, setFunctionEditorBusy] = createSignal(false);
  const [grantBusy, setGrantBusy] = createSignal(false);
  const [detailsNavigation, setDetailsNavigation] = createSignal<RunProfileDetailsRequest>();
  const [reviewAfterSave, setReviewAfterSave] = createSignal(false);
  const [checkAccessOnOpen, setCheckAccessOnOpen] = createSignal(false);
  const checkedAccess = createToolProfileAvailability({
    get profiles() {
      return props.functionProfiles.error() ? [] : props.functionProfiles.presets().filter(preset => !props.providerUpdateFor(preset));
    },
    get operations() { return props.functionTools?.grants; },
    get controls() { return props.runControls; },
    get paused() { return props.functionProfiles.loading() || !!detailsProfile() || !!editor() || !!props.externalReviewOpen; },
  });
  const toolAccess = (profile: RunProfile) => profile.family === "function-tools" ? checkedAccess(profile.preset) : undefined;
  let destinationProfileChanged = false;
  const [grantActionHost, setGrantActionHost] = createSignal<HTMLElement>();
  let detailsAccessReview: ProfileAccessReview | undefined;
  let dialogOrigin: HTMLElement | undefined;
  const [setupNavigation, setSetupNavigation] = createSignal<SetupProfileRequest>();
  const [setupLoading, setSetupLoading] = createSignal(false);
  const [setupError, setSetupError] = createSignal<string>();
  let setupGeneration = 0;
  let setupPending: AbortController | undefined;
  createEffect(() => {
    const request = props.setupProfileRequest;
    const operations = props.operations;
    const tools = props.functionTools?.profiles;
    const generation = ++setupGeneration;
    setupPending?.abort();
    untrack(() => {
      if (setupNavigation()) { setEditor(undefined); setDetailsProfile(undefined); }
      setSetupNavigation(undefined); setSetupError(undefined); setSetupLoading(false);
      setReviewAfterSave(false); destinationProfileChanged = false;
      if (!request || request.family === "profile.routing.preset.v1") return;
      setSetupNavigation(request);
      const pending = setupPending = new AbortController();
      setSetupLoading(true);
      const read = request.family === "agent.run.composition_preset.model_only.v1"
        ? operations?.listCompositionPresets({ signal: pending.signal }).then(catalog => {
          const preset = catalog.presets.find(item => item.presetId === request.profileId);
          return preset ? { family: "model-only" as const, preset, isDefault: catalog.defaultPresetId === preset.presetId } : undefined;
        })
        : request.family === "agent.run.composition_preset.sequential_trusted_host.v5"
          ? operations?.listSequentialCompositionPresets({ signal: pending.signal }).then(catalog => {
            const preset = catalog.presets.find(item => item.presetId === request.profileId);
            return preset ? { family: "sequential" as const, preset, isDefault: catalog.defaultPresetId === preset.presetId } : undefined;
          })
        : tools?.inspectFunctionToolProfile({ presetId: request.profileId, signal: pending.signal }).then(preset =>
          ({ family: "function-tools" as const, preset, isDefault: controller.sequentialPresets()?.defaultPresetId === preset.presetId }));
      void withDeadline<RunProfile | undefined>(read ?? Promise.reject(new Error("unavailable")), 8_000, "Saved profile").then(profile => {
        if (generation !== setupGeneration || pending.signal.aborted) return;
        if (!profile || profile.preset.presetId !== request.profileId || profile.preset.revision !== request.expectedRevision ||
            (profile.family === "function-tools" && (profile.preset.family !== request.family || profile.preset.status !== "active")) ||
            (profile.family === "sequential" && (profile.preset.family !== request.family || profile.preset.availability !== "available"))) {
          setSetupError("This profile changed. Return to setup to inspect its current saved revision."); return;
        }
        if (request.mode === "edit") openEdit(profile, undefined, request.toolConnection ? "tools" : request.initialStep);
        else setDetailsProfile(profile);
      }).catch(() => {
        if (generation === setupGeneration) setSetupError("The saved profile could not be read. Reconnect or return to setup to try again.");
      }).finally(() => { pending.abort(); if (generation === setupGeneration) setSetupLoading(false); });
    });
  });
  onCleanup(() => { setupGeneration += 1; setupPending?.abort(); });
  function closeSetup() {
    setupGeneration += 1; setupPending?.abort();
    setSetupNavigation(undefined); setSetupError(undefined); setSetupLoading(false);
    props.onSetupProfileClose?.();
  }
  const hasParentNavigation = () => !!detailsNavigation() || !!setupNavigation();
  const returnLabel = () => setupNavigation()?.toolConnection ? "Back to connection" : setupNavigation() ? "Back to setup" : "Back to router";
  createEffect(() => {
    const request = props.createRequest;
    if (!request) return;
    untrack(() => { openCreate(request.family); controller.setCompositionDisplayName(request.name); });
  });
  createEffect(() => {
    const request = props.detailsRequest;
    if (!request) { if (untrack(detailsNavigation)) { setDetailsNavigation(undefined); setDetailsProfile(undefined); setEditor(undefined); setReviewAfterSave(false); } return; }
    const selected = props.runProfiles.find(item => item.preset.presetId === request.candidate.presetId && (item.family === "model-only" ? "agent.run.composition_preset.model_only.v1" : item.preset.family) === request.candidate.family && item.preset.revision === request.candidate.presetRevision);
    untrack(() => {
      const state = editor();
      if (detailsNavigation() === request && ((state && editorInitialStep(state) === "tools") || reviewAfterSave())) return;
      if (detailsNavigation() && detailsNavigation() !== request) setEditor(undefined);
      if (detailsNavigation() !== request) detailsAccessReview = undefined;
      destinationProfileChanged = false;
      setReviewAfterSave(false);
      setDetailsNavigation(request);
      if (selected && request.initialStep === "tools" && selected.family === "function-tools") openEdit(selected, undefined, "tools");
      else if (selected) setDetailsProfile(selected);
      else {
        request.onAccessReview({ presetId: request.candidate.presetId, presetRevision: request.candidate.presetRevision, state: "unavailable", scope: request.candidate.family === "agent.run.composition_preset.model_only.v1" ? "text" : "profile" });
        closeDetails();
      }
    });
  });
  function closeDetails() {
    if (detailsAccessReview?.state === "checking") reportAccess({ ...detailsAccessReview, state: "unavailable" });
    detailsAccessReview = undefined;
    setDetailsProfile(undefined);
    setReviewAfterSave(false);
    setCheckAccessOnOpen(false);
    if (setupNavigation()) closeSetup();
    else if (detailsNavigation()) { setDetailsNavigation(undefined); props.onDetailsClose?.(destinationProfileChanged); }
    else restoreOrigin();
    destinationProfileChanged = false;
  }
  function reportAccess(review: ProfileAccessReview) {
    detailsAccessReview = review;
    const navigation = detailsNavigation();
    if (navigation?.candidate.presetId === review.presetId && navigation.candidate.presetRevision === review.presetRevision)
      navigation.onAccessReview(review);
  }

  const profiles = () => props.runProfiles.filter(profile =>
    [profile.preset.displayName, profile.preset.modelId, familyLabel(profile.family), providerDisplayName(profile.preset.modelProviderId, profile.preset.modelProviderPluginId)]
      .join(" ").toLowerCase().includes((props.query ?? "").trim().toLowerCase()));

  const actionDialogFamily = createMemo<RunProfileFamily | undefined>(() => {
    const state = editor();
    if (state !== undefined) return editorFamily(state);
    return deleteProfile()?.family;
  });

  function rememberOrigin(event?: MouseEvent) {
    const target = event?.currentTarget as HTMLElement | undefined;
    // The status action can disappear once the profile becomes available.
    dialogOrigin = target?.closest(".profile-inventory__status-action")
      ? target.closest("td")?.querySelector<HTMLElement>(".profile-availability") ?? target
      : target;
  }

  function restoreOrigin() {
    const origin = dialogOrigin;
    dialogOrigin = undefined;
    queueMicrotask(() => origin?.focus());
  }

  function clearErrors() {
    controller.setCompositionPresetError(undefined);
    controller.setSequentialPresetError(undefined);
    props.functionProfiles.setError(undefined);
  }

  function actionDialogError(
    family: RunProfileFamily,
    includeProviderError = false,
  ): string | undefined {
    if (family === "function-tools") return props.functionProfiles.error();
    if (props.operations === undefined) return PROFILE_AUTHORITY_ERROR;
    if (includeProviderError && controller.providerError() !== undefined) {
      return controller.providerError();
    }
    return family === "model-only"
      ? controller.compositionPresetError()
      : controller.sequentialPresetError();
  }

  const actionDialogMessage = createMemo(() => {
    const state = editor();
    if (state !== undefined) {
      return actionDialogError(editorFamily(state), true);
    }
    const pendingDelete = deleteProfile();
    return pendingDelete === undefined
      ? undefined
      : actionDialogError(pendingDelete.family);
  });

  const panelErrors = createMemo<readonly string[]>(() => {
    const ownedMessage = actionDialogMessage();
    return Array.from(
      new Set(
        [
          props.operations === undefined && actionDialogFamily() === undefined
            ? PROFILE_AUTHORITY_ERROR
            : undefined,
          editor() === undefined ? controller.providerError() : undefined,
          actionDialogFamily() === "model-only"
            ? undefined
            : controller.compositionPresetError(),
          actionDialogFamily() === "sequential"
            ? undefined
            : controller.sequentialPresetError(),
        ].filter(
          (message): message is string =>
            message !== undefined && message !== ownedMessage,
        ),
      ),
    );
  });

  function resetEditor() {
    controller.setCompositionDisplayName("");
    controller.setModelOptions([]);
    controller.invalidateSequentialOptions();
    controller.setMemoryMode("disabled");
    controller.setMemoryScopeId("default");
    clearErrors();
  }

  function preferredAgentProvider(family: RunFamily) {
    const providers = controller.agenticProviders()?.agentProviders ?? [];
    const catalog =
      family === "sequential"
        ? controller.sequentialPresets()
        : controller.compositionPresets();
    const preferredPreset =
      catalog?.presets.find(
        (preset) => preset.presetId === catalog.defaultPresetId,
      ) ?? catalog?.presets[0];
    const knownProvider = providers.find(
      (provider) => provider.providerId === preferredPreset?.agentProviderId,
    );
    return (
      knownProvider ?? (family === "model-only" ? providers[0] : undefined)
    );
  }

  function prepareFamily(family: RunFamily) {
    controller.setRunFamily(family);
    const providers = controller.agenticProviders();
    const agent = preferredAgentProvider(family);
    const model = providers?.modelProviders[0];
    controller.setAgentProviderId(agent?.providerId ?? "");
    controller.setModelProviderId(model?.providerId ?? "");
    if (family === "sequential") controller.resetAgentModel();
    else controller.setModelId("");
    controller.setCompactionProviderId("");
    if (family === "sequential" && agent !== undefined) {
      controller.invalidateSequentialOptions();
      void controller.discoverSequentialOptions(false);
    }
  }

  function openCreate(family: RunProfileFamily, event?: MouseEvent) {
    rememberOrigin(event);
    resetEditor();
    if (family !== "function-tools") prepareFamily(family);
    setMakeDefault(true);
    setEditor({ mode: "create", family });
  }

  function selectCreateFamily(family: ProfileRunType) {
    if (family === "routing") { const name = controller.compositionDisplayName(); setEditor(undefined); props.onCreateRouter?.(name); return; }
    const name = controller.compositionDisplayName();
    resetEditor();
    controller.setCompositionDisplayName(name);
    if (family !== "function-tools") prepareFamily(family);
    setEditor({ mode: "create", family });
  }

  function openEdit(profile: RunProfile, event?: MouseEvent, initialStep?: "tools") {
    if (!profileCanBeEdited(profile)) return;
    if (event) rememberOrigin(event);
    clearErrors();
    setReviewAfterSave(false);
    if (profile.family === "function-tools") {
      setEditor({ mode: "edit", profile, initialStep });
      return;
    }
    controller.setRunFamily(profile.family);
    controller.setCompositionDisplayName(profile.preset.displayName);
    controller.setAgentProviderId(profile.preset.agentProviderId);
    controller.setModelProviderId(profile.preset.modelProviderId);
    controller.setModelId(profile.preset.modelId);
    controller.setCompactionProviderId(profile.preset.compactionProviderId ?? "");
    controller.setModelOptions([]);
    if (profile.family === "sequential") {
      controller.setMemoryMode(profile.preset.memoryMode);
      controller.setMemoryRecallProviderId(
        profile.preset.memoryRecallProviderId ?? "",
      );
      controller.setMemoryObserveProviderId(
        profile.preset.memoryObserveProviderId ?? "",
      );
      controller.setMemoryScopeId(profile.preset.memoryScopeId ?? "default");
      controller.setComputerSelectionId(
        profile.preset.family ===
          "agent.run.composition_preset.sequential_trusted_host.v5"
          ? profile.preset.computerSelectionId
          : "",
      );
      controller.invalidateSequentialOptions();
      void controller.discoverSequentialOptions(
        profile.preset.memoryMode === "bound",
        false,
      );
    }
    setEditor({ mode: "edit", profile });
  }

  function closeEditor() {
    setEditor(undefined);
    if (setupNavigation()) closeSetup(); else restoreOrigin();
  }

  function dismissEditor() {
    if (functionEditorBusy()) return;
    clearErrors();
    const state = editor();
    if (state?.mode === "edit" && state.initialStep === "tools" && !setupNavigation()) {
      setEditor(undefined); setDetailsProfile(state.profile);
    } else closeEditor();
  }

  function savedToolProfile(profile: FunctionToolProfile) {
    const state = editor();
    if (state?.mode === "edit" && state.profile.family === "function-tools" && (state.initialStep === "tools" || setupNavigation()) && state.profile.preset.presetId === profile.presetId) {
      const navigation = detailsNavigation();
      if (navigation && navigation.candidate.presetRevision !== profile.revision) {
        destinationProfileChanged = true;
        navigation.onAccessReview({ presetId: navigation.candidate.presetId, presetRevision: navigation.candidate.presetRevision, state: "unavailable", scope: "profile" });
      }
      setReviewAfterSave(true);
      setDetailsProfile({ family: "function-tools", preset: profile, isDefault: state.profile.isDefault });
      setEditor(undefined);
    } else closeEditor();
    props.functionProfiles.saved(profile);
    void controller.refreshPresets();
  }

  function closeDelete() {
    setDeleteProfile(undefined);
    restoreOrigin();
  }

  function dismissDelete() {
    clearErrors();
    closeDelete();
  }

  async function submitEditor(tools?: AgentToolSelection, nativeTools?: NativeToolBindings) {
    const state = editor();
    if (state === undefined) return;
    if (
      (state.mode === "create" && state.family === "function-tools") ||
      (state.mode === "edit" && state.profile.family === "function-tools")
    )
      return;
    if (state.mode === "edit" && !profileCanBeEdited(state.profile)) {
      return;
    }
    const family = editorFamily(state);
    const succeeded =
      state.mode === "create"
        ? family === "model-only"
          ? await controller.createCompositionPreset(makeDefault())
          : await controller.createSequentialPreset(makeDefault(), tools, props.functionTools?.profiles, nativeTools)
        : state.profile.family === "model-only"
          ? await controller.replaceCompositionPreset(
              state.profile.preset.presetId,
              state.profile.preset.revision,
            )
          : state.profile.family === "sequential" &&
            (await controller.replaceSequentialPreset(state.profile.preset, tools, props.functionTools?.profiles, nativeTools));
    if (tools) await props.functionProfiles.refresh();
    if (succeeded) closeEditor();
  }

  async function changeDefault(profile: RunProfile) {
    if (!profileCanChangeDefault(profile)) return;
    if (profile.isDefault) {
      if (profile.family === "model-only") {
        await controller.clearDefaultCompositionPreset();
      } else {
        await controller.clearDefaultSequentialPreset(profile.preset);
      }
    } else if (profile.family === "model-only") {
      await controller.setDefaultCompositionPreset(
        profile.preset.presetId,
        profile.preset.revision,
      );
    } else {
      await controller.setDefaultSequentialPreset(
        profile.preset.presetId,
        profile.preset.revision,
      );
    }
  }

  async function confirmDelete() {
    const profile = deleteProfile();
    if (profile === undefined) return;
    const succeeded =
      profile.family === "function-tools"
        ? await props.functionProfiles.remove(profile.preset)
        : profile.family === "model-only"
          ? await controller.confirmDeleteCompositionPreset(
              profile.preset.presetId,
              profile.preset.revision,
            )
          : await controller.confirmDeleteSequentialPreset(
              profile.preset.presetId,
              profile.preset.revision,
            );
    if (succeeded) {
      if (profile.family === "function-tools") await controller.refreshPresets();
      closeDelete();
    }
  }

  return (
    <>
      <Show when={props.toolbarActionMount()}>
        {(mount) => (
          <Portal mount={mount()}>
            <UiTooltip
              label="Create a Basic Inference, Agent or Router profile. Add MCP connections and tools to any Agent profile, including one you already use. Deleting a profile preserves run and conversation history."
              enterDelayMs={180}
            >
              {(descriptionId) => (
                <Button variant="primary"
                  class="system-action"
                  type="button"
                  aria-describedby={descriptionId}
                  disabled={
                    props.operations === undefined ||
                    controller.providersLoading() ||
                    controller.presetsLoading() ||
                    controller.busyPresetId() !== undefined
                  }
                  onClick={(event) => openCreate("model-only", event)}
                >
                  Create profile
                </Button>
              )}
            </UiTooltip>
          </Portal>
        )}
      </Show>

      <section class="profile-inventory" aria-label="Run profiles">
        <For each={panelErrors()}>
          {(message) => <ProfileError message={message} />}
        </For>

        <Show
          when={profiles().length + (props.additionalCount ?? 0) > 0}
          fallback={
            <Show when={!controller.presetsLoading()}>
              <div class="profile-inventory__empty">
                <strong>{(props.runProfiles.length + (props.additionalTotal ?? 0)) ? "No matching profiles" : "No run profiles yet"}</strong>
                <p>
                  {(props.runProfiles.length + (props.additionalTotal ?? 0)) ? "Try a different name, provider or model." : "Create a Basic Inference, Agent or Router profile. You can add Memory and tools later."}
                </p>
              </div>
            </Show>
          }
        >
          <div
            class="system-inventory__scroll profile-inventory__scroll"
            aria-label="Run profiles table"
            tabIndex={0}
          >
            <table
              class="system-inventory__table profile-inventory__table"
              aria-label="Run profiles"
            >
              <thead>
                <tr>
                  <th scope="col">Profile</th>
                  <th scope="col">Provider and model</th>
                  <th scope="col">Status</th>
                  <th scope="col">Default</th>
                  <th class="profile-inventory__actions-heading" scope="col">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                <For each={profiles()}>
                  {(profile) => (
                    <RunProfileRow
                      profile={profile}
                      providerUpdate={props.providerUpdateFor(profile.preset)}
                      onOpenPlugin={props.onOpenPlugin}
                      toolAccess={toolAccess(profile)}
                      busy={
                        controller.busyPresetId() !== undefined ||
                        props.functionProfiles.busy()
                      }
                      mutable={
                        profile.family === "function-tools"
                          ? props.functionTools?.profiles !== undefined
                          : props.operations !== undefined
                      }
                      onDetails={(event, checkAccess = false) => {
                        rememberOrigin(event);
                        clearErrors();
                        setCheckAccessOnOpen(checkAccess);
                        setDetailsProfile(profile);
                      }}
                      onReviewTools={event => openEdit(profile, event, "tools")}
                      onEdit={(event) => openEdit(profile, event)}
                      onDebug={props.agentDebugger && profile.family !== "model-only" ? (event) => {
                        rememberOrigin(event);
                        setDebugProfile(profile);
                      } : undefined}
                      onDefault={() => void changeDefault(profile)}
                      onDelete={(event) => {
                        rememberOrigin(event);
                        clearErrors();
                        setDeleteProfile(profile);
                      }}
                    />
                  )}
                </For>
                {props.additionalRows?.()}
              </tbody>
            </table>
          </div>
        </Show>

        <p class="profile-inventory__count">Run profiles: {profiles().length + (props.additionalCount ?? 0)}{props.query?.trim() ? ` of ${props.runProfiles.length + (props.additionalTotal ?? 0)}` : ""}{props.functionProfiles.nextAfter() ? "+" : ""}</p>
        <Show
          when={
            props.functionProfiles.error() &&
            actionDialogFamily() !== "function-tools"
          }
        >
          <ProfileError message={props.functionProfiles.error()!} />
        </Show>
        <Show when={props.functionProfiles.notice()}>
          {(message) => (
            <UiAlert severity="info" role="status">
              {message()}
            </UiAlert>
          )}
        </Show>
        <Show when={props.functionProfiles.nextAfter()}>
          <Button variant="quiet"
            type="button"
            class="system-action system-action--quiet"
            disabled={props.functionProfiles.loading()}
            onClick={() => void props.functionProfiles.refresh(true)}
          >
            Load more Agent profiles
          </Button>
        </Show>

        <Show when={props.agentDebugger && debugProfile()}>{profile =>
          <AgentDebuggerDialog operations={props.agentDebugger!} presetId={profile().preset.presetId}
            expectedRevision={profile().preset.revision} displayName={profile().preset.displayName}
            onClose={() => { setDebugProfile(undefined); restoreOrigin(); }} />
        }</Show>
        <Show when={editor()}>
          {(state) => (
            <ProfileDialog
              title={
                state().mode === "create"
                  ? "Create run profile"
                  : "Edit run profile"
              }
              description={editorDescription(state())}
              alertMessage={actionDialogError(editorFamily(state()), true)}
              closeLabel="Cancel profile changes"
              wizard
              locked={
                functionEditorBusy() || controller.busyPresetId() !== undefined
              }
              onClose={dismissEditor}
            >
              <Show
                when={editorFamily(state()) === "function-tools"}
                fallback={
                  <SystemRunProfileEditor
                    family={editorFamily(state()) as RunFamily}
                    createMode={state().mode === "create"}
                    makeDefault={makeDefault()}
                    operationsAvailable={props.operations !== undefined}
                    nativeToolOperations={props.operations}
                    agenticHostAvailable={props.agenticHost !== undefined}
                    controller={controller}
                    memoryManagement={props.memoryManagement}
                    onFamilyChange={selectCreateFamily}
                    functionTools={props.functionTools}
                    preset={sequentialPreset(state())}
                    onBusyChange={setFunctionEditorBusy}
                    onMakeDefaultChange={setMakeDefault}
                    onCancel={dismissEditor}
                    onSubmit={(tools, nativeTools) => void submitEditor(tools, nativeTools)}
                  />
                }
              >
                <FunctionToolProfileEditor
                  preset={functionPreset(state())}
                  initialStep={editorInitialStep(state())}
                  toolConnection={setupNavigation()?.toolConnection}
                  reviewPermissionsAfterSave={editorInitialStep(state()) === "tools" || !!setupNavigation()}
                  services={props.functionTools}
                  nativeToolOperations={props.operations}
                  providers={controller.agenticProviders()}
                  memoryManagement={props.memoryManagement}
                  draftName={controller.compositionDisplayName()}
                  onNameChange={controller.setCompositionDisplayName}
                  onSaved={savedToolProfile}
                  onInspectSaved={() => {
                    props.functionProfiles.inspectUncertainSave();
                    closeEditor();
                  }}
                  onCancel={dismissEditor}
                  onBusyChange={setFunctionEditorBusy}
                  onSelectFamily={
                    state().mode === "create" ? selectCreateFamily : undefined
                  }
                />
              </Show>
            </ProfileDialog>
          )}
        </Show>

        <Show when={setupLoading() || setupError()}>
          <ProfileDialog title="Saved profile" description="Review the exact profile selected in setup." closeLabel="Close setup profile" onClose={closeSetup}
            footer={<Button variant="secondary" onClick={closeSetup}>Back to setup</Button>}>
            <Show when={setupLoading()}><p role="status">Reading saved profile…</p></Show>
            <Show when={setupError()}>{message => <ProfileError message={message()} />}</Show>
          </ProfileDialog>
        </Show>
        <Show when={detailsProfile()}>
          {(profile) => (
            <ProfileDialog
              title={profile().preset.displayName}
              description={`${familyLabel(profile().family)} profile details`}
              closeLabel="Close profile details"
              locked={grantBusy()}
              onClose={closeDetails}
              footer={<div class="profile-access-footer" ref={setGrantActionHost} />}
            >
              <ProfileDetails
                profile={profile()}
                providerUpdate={props.providerUpdateFor(profile().preset)}
                onOpenPlugin={!hasParentNavigation() && props.onOpenPlugin ? id => {
                  closeDetails();
                  props.onOpenPlugin?.(id);
                } : undefined}
                toolAccess={toolAccess(profile())}
                checkAccessOnOpen={checkAccessOnOpen()}
                profileReasoning={props.operations?.profileReasoning}
                agenticHost={props.agenticHost}
                functionTools={props.functionTools?.profiles}
                grants={props.functionTools?.grants}
                runControls={props.runControls}
                onOpenRunControls={props.onOpenRunControls}
                onOpenConnectionTools={props.onOpenConnectionTools ? target => { if (setupNavigation()) setDetailsProfile(undefined); else closeDetails(); props.onOpenConnectionTools?.(target); } : undefined}
                onGrantBusyChange={setGrantBusy}
                onPermissionsChanged={props.onRunProfilesChanged}
                onAccessReview={detailsNavigation() ? reportAccess : undefined}
                basicInputScope={setupNavigation() && !setupNavigation()?.toolConnection ? "text" : undefined}
                reviewAfterSave={reviewAfterSave()}
                grantActionHost={grantActionHost()}
                onReturn={closeDetails}
                returnLabel={hasParentNavigation() ? returnLabel() : "Done"}
                onReviewTools={() => {
                  const current = profile();
                  setDetailsProfile(undefined);
                  openEdit(current, undefined, "tools");
                }}
              />
            </ProfileDialog>
          )}
        </Show>

        <Show when={deleteProfile()}>
          {(profile) => (
            <ProfileDialog
              danger
              title={`Delete ${profile().preset.displayName}?`}
              description="This removes the profile from active selection. Durable history is preserved."
              alertMessage={actionDialogError(profile().family)}
              closeLabel="Cancel profile deletion"
              locked={controller.busyPresetId() !== undefined || props.functionProfiles.busy()}
              onClose={dismissDelete}
            >
              <div class="profile-delete-summary">
                <strong>{profile().preset.displayName}</strong>
                <span>{familyLabel(profile().family)}</span>
                <span>{profile().preset.modelId}</span>
              </div>
              <Show when={profile().isDefault}>
                <UiAlert severity="warning">
                  This is the {familyDefaultLabel(profile().family)}. Deleting
                  it leaves that family without a default until you choose
                  another profile.
                </UiAlert>
              </Show>
              <div class="profile-subdialog__actions">
                <Button variant="quiet"
                  class="system-action system-action--quiet"
                  type="button"
                  disabled={
                    controller.busyPresetId() !== undefined ||
                    props.functionProfiles.busy()
                  }
                  onClick={dismissDelete}
                >
                  Cancel
                </Button>
                <UiAsyncButton variant="quiet"
                  class="system-action profile-danger-action"
                  type="button"
                  disabled={
                    controller.busyPresetId() !== undefined ||
                    props.functionProfiles.busy()
                  }
                  onClick={confirmDelete}
                >
                  Delete profile
                </UiAsyncButton>
              </div>
            </ProfileDialog>
          )}
        </Show>
      </section>
    </>
  );
}

function RunProfileRow(props: {
  readonly profile: RunProfile;
  readonly providerUpdate?: PluginLifecycleProjection;
  readonly onOpenPlugin?: (pluginId: string) => void;
  readonly toolAccess?: ToolProfileAccess;
  readonly busy: boolean;
  readonly mutable: boolean;
  readonly onDetails: (event: MouseEvent, checkAccess?: boolean) => void;
  readonly onReviewTools: (event: MouseEvent) => void;
  readonly onEdit: (event: MouseEvent) => void;
  readonly onDebug?: (event: MouseEvent) => void;
  readonly onDefault: () => void;
  readonly onDelete: (event: MouseEvent) => void;
}) {
  const profile = () => props.profile;
  const status = () => profileStatus(profile(), props.toolAccess, props.providerUpdate);
  return <tr data-profile-id={profile().preset.presetId}>
    <th scope="row"><strong class="profile-inventory__name">{profile().preset.displayName}</strong>
      <span class="profile-inventory__secondary">{familyLabel(profile().family)}</span>
      <Show when={profileIsHistoricalReadOnly(profile())}><span class="profile-inventory__secondary">Historical · read-only</span></Show>
    </th>
    <td><span class="profile-provider-model">{providerDisplayName(profile().preset.modelProviderId, profile().preset.modelProviderPluginId)} <code>({profile().preset.modelId})</code></span></td>
    <td><UiTooltip label={status().help ?? status().message!}>{id =>
      <Badge class="br-badge profile-availability" data-status={status().state}
        data-tone={status().state === "available" ? "success" : ["checking", "on_demand"].includes(status().state) ? "neutral" : status().state === "unavailable" ? "danger" : "warning"}
        aria-describedby={id} tabIndex={0}>{status().label}</Badge>
    }</UiTooltip>
      <Show when={status().caption}>{caption => <span class="profile-inventory__secondary">{caption()}</span>}</Show>
      <Show when={status().action}>{label =>
        <Button variant="quiet" class="profile-inventory__status-action" disabled={props.busy}
          aria-label={`${label()} for ${profile().preset.displayName}`}
          onClick={event => {
            if (props.providerUpdate && props.onOpenPlugin) props.onOpenPlugin(props.providerUpdate.pluginId);
            else if (status().state === "tools_changed") props.onReviewTools(event);
            else props.onDetails(event, true);
          }}>{label()}</Button>
      }</Show>
    </td>
    <td><Show when={profile().isDefault} fallback={<span class="system-muted">—</span>}>
      <UiTooltip label={familyDefaultLabel(profile().family)}>{id =>
        <Badge class="br-badge profile-default-badge" aria-describedby={id} tabIndex={0}>Default</Badge>
      }</UiTooltip>
    </Show></td>
    <td><div class="profile-inventory__row-actions">
      <ProfileIconAction icon="eye" label={`View details for ${profile().preset.displayName}`} onClick={props.onDetails} />
      <Show when={props.onDebug}>{onDebug =>
        <ProfileIconAction icon="code" label={`Open Agent debugger for ${profile().preset.displayName}`}
          tooltip="Inspect Agent inputs and recent model requests" onClick={onDebug()} />
      }</Show>
      <Show when={profileCanBeEdited(profile())}>
        <ProfileIconAction icon="edit" primary label={`Edit ${profile().preset.displayName}`} disabled={!props.mutable || props.busy} onClick={props.onEdit} />
      </Show>
      <Show when={profileCanChangeDefault(profile())}>
        <ProfileIconAction icon={profile().isDefault ? "reset" : "star"}
          label={`${profile().isDefault ? "Clear default for" : "Make default"} ${profile().preset.displayName}`}
          disabled={!props.mutable || props.busy} onClick={props.onDefault} />
      </Show>
      <ProfileIconAction icon="trash" danger label={`Delete ${profile().preset.displayName}`} disabled={!props.mutable || props.busy} onClick={props.onDelete} />
    </div></td>
  </tr>;
}

function editorInitialStep(state: EditorState) {
  return state.mode === "edit" ? state.initialStep : undefined;
}

function profileCanBeEdited(profile: RunProfile): boolean {
  if (profile.family === "model-only" || profile.family === "function-tools")
    return true;
  return (
    profile.preset.family ===
      "agent.run.composition_preset.sequential_trusted_host.v4" ||
    profile.preset.family ===
      "agent.run.composition_preset.sequential_trusted_host.v5"
  );
}

function profileCanChangeDefault(profile: RunProfile): boolean {
  return (
    profile.isDefault ||
    profile.family === "model-only" ||
    profile.family === "function-tools" ||
    profile.preset.family ===
      "agent.run.composition_preset.sequential_trusted_host.v5"
  );
}

function profileIsHistoricalReadOnly(profile: RunProfile): boolean {
  return (
    profile.family === "sequential" &&
    (profile.preset.family ===
      "agent.run.composition_preset.sequential_trusted_host.v1" ||
      profile.preset.family ===
        "agent.run.composition_preset.sequential_trusted_host.v2" ||
      profile.preset.family ===
        "agent.run.composition_preset.sequential_trusted_host.v3")
  );
}

const PROFILE_AUTHORITY_ERROR =
  "Trusted command authority is required to create or change profiles. Saved profiles remain readable.";

function functionPreset(state: EditorState): FunctionToolProfile | undefined {
  return state.mode === "edit" && state.profile.family === "function-tools"
    ? state.profile.preset
    : undefined;
}

function sequentialPreset(state: EditorState): SequentialCompositionPreset | undefined {
  return state.mode === "edit" && state.profile.family === "sequential" ? state.profile.preset : undefined;
}

function editorFamily(state: EditorState): RunProfileFamily {
  return state.mode === "create" ? state.family : state.profile.family;
}

function editorDescription(state: EditorState): string {
  return state.mode === "create"
    ? "Set up the way your agent works, one step at a time."
    : `Review and update ${state.profile.preset.displayName}.`;
}
