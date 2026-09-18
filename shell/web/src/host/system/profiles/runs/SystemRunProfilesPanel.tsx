import { For, Show, createMemo, createSignal } from "solid-js";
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
  shortIdentity,
} from "../catalog/SystemProfilePresentation";
import { SystemRunProfileEditor } from "./SystemRunProfileEditor";
import { UiTooltip } from "../../../ui/UiPrimitives";
import type {
  FunctionToolProfile,
  FunctionToolProfileOperations,
  AgentToolSelection,
} from "../../../../contracts/functionTools/functionTools";
import { FunctionToolProfileTools } from "../functionTools/FunctionToolProfileTools";
import { FunctionToolGrantPanel } from "../../../permissions/FunctionToolGrantPanel";
import type { FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import type {
  FunctionToolProfileServices,
  FunctionToolProfilesController,
} from "../functionTools/functionToolProfilesController";
import { FunctionToolProfileEditor } from "../functionTools/FunctionToolProfileEditor";
import type { ProfileMemoryManagement } from "../configuration/ProfileMemoryFields";
import type { AgenticRunDefaultsSource } from "../../../../contracts/agents/agenticRunDefaults";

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

interface SystemRunProfilesPanelProps extends SystemProfilesControllerProps {
  readonly runProfiles: readonly RunProfile[];
  readonly functionTools?: FunctionToolProfileServices;
  readonly functionProfiles: FunctionToolProfilesController;
  readonly controller: SystemProfilesController;
  readonly toolbarActionMount: () => HTMLDivElement | undefined;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly agenticRunDefaults?: AgenticRunDefaultsSource;
  readonly onOpenAgenticSettings?: () => void;
}

export function SystemRunProfilesPanel(props: SystemRunProfilesPanelProps) {
  const controller = props.controller;
  const [editor, setEditor] = createSignal<EditorState>();
  const [detailsProfile, setDetailsProfile] = createSignal<RunProfile>();
  const [deleteProfile, setDeleteProfile] = createSignal<RunProfile>();
  const [makeDefault, setMakeDefault] = createSignal(true);
  const [functionEditorBusy, setFunctionEditorBusy] = createSignal(false);
  const [grantBusy, setGrantBusy] = createSignal(false);
  let dialogOrigin: HTMLElement | undefined;

  const profiles = () => props.runProfiles;

  const actionDialogFamily = createMemo<RunProfileFamily | undefined>(() => {
    const state = editor();
    if (state !== undefined) return editorFamily(state);
    return deleteProfile()?.family;
  });

  function rememberOrigin(event?: MouseEvent) {
    dialogOrigin = event?.currentTarget as HTMLElement | undefined;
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
    controller.setSequentialOptions(undefined);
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
    controller.setModelId("");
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

  function selectCreateFamily(family: RunProfileFamily) {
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
    if (profile.family === "function-tools") {
      setEditor({ mode: "edit", profile, initialStep });
      return;
    }
    controller.setRunFamily(profile.family);
    controller.setCompositionDisplayName(profile.preset.displayName);
    controller.setAgentProviderId(profile.preset.agentProviderId);
    controller.setModelProviderId(profile.preset.modelProviderId);
    controller.setModelId(profile.preset.modelId);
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
    restoreOrigin();
  }

  function dismissEditor() {
    if (functionEditorBusy()) return;
    clearErrors();
    closeEditor();
  }

  function closeDelete() {
    setDeleteProfile(undefined);
    restoreOrigin();
  }

  function dismissDelete() {
    clearErrors();
    closeDelete();
  }

  async function submitEditor(tools?: AgentToolSelection) {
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
          : await controller.createSequentialPreset(makeDefault(), tools, props.functionTools?.profiles)
        : state.profile.family === "model-only"
          ? await controller.replaceCompositionPreset(
              state.profile.preset.presetId,
              state.profile.preset.revision,
            )
          : state.profile.family === "sequential" &&
            (await controller.replaceSequentialPreset(state.profile.preset, tools, props.functionTools?.profiles));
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
              label="Create a Basic Inference or Agent profile. Add MCP connections and tools to any Agent profile, including one you already use. Deleting a profile preserves run and conversation history."
              enterDelayMs={180}
            >
              {(descriptionId) => (
                <button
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
                </button>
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
          when={profiles().length > 0}
          fallback={
            <Show when={!controller.presetsLoading()}>
              <div class="profile-inventory__empty">
                <strong>No run profiles yet</strong>
                <p>
                  Create a Basic Inference or Agent profile. You can add MCP
                  connections and tools to an Agent at any time.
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
                  <th scope="col">Capabilities</th>
                  <th scope="col">Status</th>
                  <th scope="col">Family default</th>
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
                      busy={
                        controller.busyPresetId() !== undefined ||
                        props.functionProfiles.busy()
                      }
                      mutable={
                        profile.family === "function-tools"
                          ? props.functionTools?.profiles !== undefined
                          : props.operations !== undefined
                      }
                      onDetails={(event) => {
                        rememberOrigin(event);
                        clearErrors();
                        setDetailsProfile(profile);
                      }}
                      onEdit={(event) => openEdit(profile, event)}
                      onDefault={() => void changeDefault(profile)}
                      onDelete={(event) => {
                        rememberOrigin(event);
                        clearErrors();
                        setDeleteProfile(profile);
                      }}
                    />
                  )}
                </For>
              </tbody>
            </table>
          </div>
        </Show>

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
            <p role="status" class="system-callout">
              {message()}
            </p>
          )}
        </Show>
        <Show when={props.functionProfiles.nextAfter()}>
          <button
            type="button"
            class="system-action system-action--quiet"
            disabled={props.functionProfiles.loading()}
            onClick={() => void props.functionProfiles.refresh(true)}
          >
            Load more Agent profiles
          </button>
        </Show>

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
                    agenticHostAvailable={props.agenticHost !== undefined}
                    controller={controller}
                    memoryManagement={props.memoryManagement}
                    onFamilyChange={selectCreateFamily}
                    functionTools={props.functionTools}
                    preset={sequentialPreset(state())}
                    onBusyChange={setFunctionEditorBusy}
                    onMakeDefaultChange={setMakeDefault}
                    onCancel={dismissEditor}
                    onSubmit={(tools) => void submitEditor(tools)}
                  />
                }
              >
                <FunctionToolProfileEditor
                  preset={functionPreset(state())}
                  initialStep={editorInitialStep(state())}
                  services={props.functionTools}
                  providers={controller.agenticProviders()}
                  memoryManagement={props.memoryManagement}
                  draftName={controller.compositionDisplayName()}
                  onNameChange={controller.setCompositionDisplayName}
                  onSaved={(profile) => {
                    props.functionProfiles.saved(profile);
                    void controller.refreshPresets();
                    closeEditor();
                  }}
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

        <Show when={detailsProfile()}>
          {(profile) => (
            <ProfileDialog
              title={profile().preset.displayName}
              description={`${familyLabel(profile().family)} profile details`}
              closeLabel="Close profile details"
              locked={grantBusy()}
              onClose={() => {
                setDetailsProfile(undefined);
                restoreOrigin();
              }}
            >
              <ProfileDetails
                profile={profile()}
                functionTools={props.functionTools?.profiles}
                grants={props.functionTools?.grants}
                agenticRunDefaults={props.agenticRunDefaults}
                onOpenAgenticSettings={props.onOpenAgenticSettings}
                onGrantBusyChange={setGrantBusy}
                onReviewTools={() => {
                  const current = profile();
                  setDetailsProfile(undefined);
                  openEdit(current, undefined, "tools");
                }}
              />
              <div class="profile-subdialog__actions">
                <button
                  class="system-action"
                  type="button"
                  disabled={grantBusy()}
                  onClick={() => {
                    setDetailsProfile(undefined);
                    restoreOrigin();
                  }}
                >
                  Done
                </button>
              </div>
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
              onClose={dismissDelete}
            >
              <div class="profile-delete-summary">
                <strong>{profile().preset.displayName}</strong>
                <span>{familyLabel(profile().family)}</span>
                <span>{profile().preset.modelId}</span>
              </div>
              <Show when={profile().isDefault}>
                <p class="system-callout system-callout--warning">
                  This is the {familyDefaultLabel(profile().family)}. Deleting
                  it leaves that family without a default until you choose
                  another profile.
                </p>
              </Show>
              <div class="profile-subdialog__actions">
                <button
                  class="system-action system-action--quiet"
                  type="button"
                  disabled={
                    controller.busyPresetId() !== undefined ||
                    props.functionProfiles.busy()
                  }
                  onClick={dismissDelete}
                >
                  Cancel
                </button>
                <button
                  class="system-action system-action--danger"
                  type="button"
                  disabled={
                    controller.busyPresetId() !== undefined ||
                    props.functionProfiles.busy()
                  }
                  onClick={() => void confirmDelete()}
                >
                  Delete profile
                </button>
              </div>
            </ProfileDialog>
          )}
        </Show>
      </section>
    </>
  );
}

function profileStatus(profile: RunProfile) {
  const { availability, availabilityReason } = profile.preset;
  // A saved tool profile's listing does not inspect permissions. Its normal
  // placeholder describes an active profile, not a failed availability check.
  const activeToolProfile = profile.family === "function-tools"
    && profile.preset.status === "active"
    && availability === "indeterminate"
    && availabilityReason === "function_tool_run_review_required";
  if (availability === "available" || activeToolProfile)
    return { label: "Active", state: "active", message: undefined };
  if (availability === "unavailable")
    return {
      label: "Unavailable", state: "unavailable",
      message: "This profile is unavailable. Review its settings, plugins and connections.",
    };
  return {
    label: "Unknown", state: "unknown",
    message: "This profile’s status could not be determined. Refresh profiles to try again.",
  };
}

function RunProfileRow(props: {
  readonly profile: RunProfile;
  readonly busy: boolean;
  readonly mutable: boolean;
  readonly onDetails: (event: MouseEvent) => void;
  readonly onEdit: (event: MouseEvent) => void;
  readonly onDefault: () => void;
  readonly onDelete: (event: MouseEvent) => void;
}) {
  const profile = () => props.profile;
  const status = () => profileStatus(profile());
  return (
    <tr data-profile-id={profile().preset.presetId}>
      <td>
        <strong class="profile-inventory__name">
          {profile().preset.displayName}
        </strong>
        <span class="profile-family-chip" data-family={profile().family}>
          {familyLabel(profile().family)}
        </span>
      </td>
      <td>
        <strong>
          {providerDisplayName(
            profile().preset.modelProviderId,
            profile().preset.modelProviderPluginId,
          )}
        </strong>
        <span class="profile-inventory__secondary">
          {profile().preset.modelId}
        </span>
      </td>
      <td>
        <span class="profile-capability-summary">
          Agent + model
          <Show when={profile().family === "sequential"}>
            {" + Memory + computer"}
          </Show>
          <Show when={profile().family === "function-tools"}>
            {" + Memory + computer + selected tools"}
          </Show>
        </span>
        <Show when={profileIsHistoricalReadOnly(profile())}>
          <span class="profile-inventory__secondary">
            This historical profile format is read-only.
          </span>
        </Show>
      </td>
      <td>
        <span
          class="profile-availability"
          data-status={status().state}
          title={status().message}
        >
          {status().label}
        </span>
      </td>
      <td>
        <Show
          when={profile().isDefault}
          fallback={
            <span class="profile-family-default">
              Not default
            </span>
          }
        >
          <span class="profile-family-default profile-family-default--active">
            {familyDefaultLabel(profile().family)}
          </span>
        </Show>
      </td>
      <td>
        <div class="profile-inventory__row-actions">
          <button
            type="button"
            class="system-action system-action--quiet"
            aria-label={`View details for ${profile().preset.displayName}`}
            onClick={props.onDetails}
          >
            Details
          </button>
          <Show when={profileCanBeEdited(profile())}>
            <button
              type="button"
              class="system-action system-action--quiet"
              aria-label={`Edit ${profile().preset.displayName}`}
              disabled={!props.mutable || props.busy}
              onClick={props.onEdit}
            >
              Edit
            </button>
          </Show>
          <Show when={profileCanChangeDefault(profile())}>
            <button
              type="button"
              class="system-action system-action--quiet"
              aria-label={`${profile().isDefault ? "Clear default for" : "Make default"} ${profile().preset.displayName}`}
              disabled={!props.mutable || props.busy}
              onClick={props.onDefault}
            >
              {profile().isDefault ? "Clear default" : "Make default"}
            </button>
          </Show>
          <button
            type="button"
            class="system-action system-action--quiet system-action--danger"
            aria-label={`Delete ${profile().preset.displayName}`}
            disabled={!props.mutable || props.busy}
            onClick={props.onDelete}
          >
            Delete
          </button>
        </div>
      </td>
    </tr>
  );
}

export function ProfileDetails(props: {
  readonly profile: RunProfile;
  readonly functionTools?: FunctionToolProfileOperations;
  readonly grants?: FunctionToolGrantOperations;
  readonly onGrantBusyChange?: (busy: boolean) => void;
  readonly agenticRunDefaults?: AgenticRunDefaultsSource;
  readonly onOpenAgenticSettings?: () => void;
  readonly onReviewTools?: () => void;
  readonly defaultKnown?: boolean;
}) {
  const preset = () => props.profile.preset;
  const status = () => profileStatus(props.profile);
  return (
    <div class="profile-details">
      <Show when={props.profile.family === "function-tools" ? props.profile.preset : undefined}>
        {(profile) => (
          <FunctionToolGrantPanel
            profile={profile()}
            operations={props.grants}
            runDefaults={props.agenticRunDefaults}
            onOpenRunSettings={props.onOpenAgenticSettings}
            onReviewTools={props.onReviewTools}
            onBusyChange={props.onGrantBusyChange}
          />
        )}
      </Show>
      <dl class="profile-details__summary">
        <div>
          <dt>Family</dt>
          <dd>{familyLabel(props.profile.family)}</dd>
        </div>
        <div>
          <dt>Status</dt>
          <dd>{status().label}</dd>
        </div>
        <Show when={props.defaultKnown !== false}>
          <div>
            <dt>Family default</dt>
            <dd>{props.profile.isDefault ? "Yes" : "No"}</dd>
          </div>
        </Show>
        <div>
          <dt>Model</dt>
          <dd>{preset().modelId}</dd>
        </div>
        <Show when={props.profile.family !== "model-only"}>
          <div>
            <dt>Memory</dt>
            <dd>
              {props.profile.family !== "model-only" &&
              props.profile.preset.memoryMode === "bound"
                ? `Collection · ${props.profile.preset.memoryScopeId}`
                : "Off"}
            </dd>
          </div>
          <Show when={props.profile.family !== "function-tools"}><div>
            <dt>Computer</dt>
            <dd>
              {props.profile.family !== "model-only"
                ? shortIdentity(computerProfileIdentity(props.profile.preset))
                : "—"}
            </dd>
          </div></Show>
        </Show>
      </dl>
      <Show when={status().message}>
        {(message) => (
          <p class="system-callout system-callout--warning">
            {message()}
          </p>
        )}
      </Show>
      <Show when={props.profile.family !== "function-tools" && profileHasNativeToolBindings(props.profile)}>
        <p class="system-callout">
          Native-tool bindings are preserved when you save profile edits.
        </p>
      </Show>
      <Show
        when={
          props.profile.family === "function-tools"
            ? props.profile.preset
            : undefined
        }
      >
        {(profile) => (
          <FunctionToolProfileTools profile={profile()} operations={props.functionTools} />
        )}
      </Show>
      <details class="profile-technical-details">
        <summary>Technical identifiers</summary>
        <dl>
          <div>
            <dt>Profile ID</dt>
            <dd>{preset().presetId}</dd>
          </div>
          <div>
            <dt>Agent provider</dt>
            <dd>{preset().agentProviderId}</dd>
          </div>
          <div>
            <dt>Agent plugin</dt>
            <dd>{preset().agentProviderPluginId}</dd>
          </div>
          <div>
            <dt>Model provider</dt>
            <dd>{preset().modelProviderId}</dd>
          </div>
          <div>
            <dt>Model plugin</dt>
            <dd>{preset().modelProviderPluginId}</dd>
          </div>
          <div>
            <dt>Revision</dt>
            <dd>{preset().revision}</dd>
          </div>
          <Show when={preset().availabilityReason}>
            {(reason) => <div><dt>Status reason</dt><dd>{reason()}</dd></div>}
          </Show>
          <Show when={props.profile.family === "function-tools" ? props.profile.preset : undefined}>
            {(profile) => <div><dt>Computer selection</dt><dd>{computerProfileIdentity(profile())}</dd></div>}
          </Show>
        </dl>
      </details>
    </div>
  );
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

function profileHasNativeToolBindings(profile: RunProfile): boolean {
  return (
    profile.family !== "model-only" &&
    (profile.preset.imageGenerationProviderId !== null ||
      profile.preset.webSearchProviderId !== null)
  );
}

function computerProfileIdentity(
  preset: SequentialCompositionPreset | FunctionToolProfile,
): string {
  return "computerSelectionId" in preset
    ? preset.computerSelectionId
    : preset.computerResourceReference;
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

export function familyLabel(family: RunProfileFamily): string {
  return family === "model-only" ? "Basic Inference" : "Agent";
}

export function familyDefaultLabel(family: RunProfileFamily): string {
  return family === "model-only"
    ? "Default for Basic Inference"
    : "Default for Agent runs";
}
