import { Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";

import { withDeadline } from "../../../../composition/lifecycle";
import type { FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import type {
  FunctionToolProfile,
  FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { AgenticRunDefaultsSource } from "../../../../contracts/agents/agenticRunDefaults";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import type { ProfileMemoryManagement } from "../configuration/ProfileMemoryFields";
import { FunctionToolProfileEditor } from "./FunctionToolProfileEditor";
import { ProfileDetails } from "../runs/SystemRunProfilesPanel";
import { ProfileDialog, ProfileError } from "../catalog/SystemProfilePresentation";
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";

export function FunctionToolProfileDetailsNavigation(props: {
  readonly request: FunctionToolProfileDetailsNavigationRequest | undefined;
  readonly operations: FunctionToolProfileOperations | undefined;
  readonly grants: FunctionToolGrantOperations | undefined;
  readonly services?: FunctionToolProfileServices;
  readonly providers?: AgenticProviderCatalog;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly onSaved?: (profile: FunctionToolProfile) => void;
  readonly onInspectSaved?: () => void;
  readonly defaultPresetId?: string | null;
  readonly agenticRunDefaults?: AgenticRunDefaultsSource;
  readonly onOpenAgenticSettings?: () => void;
  readonly onClose: () => void;
}) {
  const [profile, setProfile] = createSignal<FunctionToolProfile>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [busy, setBusy] = createSignal(false);
  const [editingTools, setEditingTools] = createSignal(false);
  let active: AbortController | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let sequence = 0;

  createEffect(() => {
    const navigation = props.request;
    const operations = props.operations;
    const version = ++sequence;
    active?.abort();
    active = undefined;
    setProfile(undefined);
    setError(undefined);
    setLoading(false);
    setEditingTools(false);
    setBusy(false);
    if (!navigation) return;
    queueMicrotask(() => {
      if (version === sequence) closeButton?.focus();
    });
    if (!operations) {
      setError("Reconnect to open this profile's current details.");
      return;
    }
    const target = navigation.target;
    if (
      !Number.isInteger(target.computerAllowance) ||
      target.computerAllowance < 1 || target.computerAllowance > 16 ||
      !Number.isInteger(target.delegationLifetimeSeconds) ||
      target.delegationLifetimeSeconds < 1 || target.delegationLifetimeSeconds > 3600
    ) {
      setError(
        "The Run limits are invalid. Return to the conversation and check its settings.",
      );
      return;
    }
    const controller = (active = new AbortController());
    setLoading(true);
    untrack(() => void read(navigation, operations, controller, version));
  });
  onCleanup(() => {
    sequence += 1;
    active?.abort();
  });

  async function read(
    navigation: FunctionToolProfileDetailsNavigationRequest,
    operations: FunctionToolProfileOperations,
    controller: AbortController,
    version: number,
  ) {
    try {
      const current = await withDeadline(
        operations.inspectFunctionToolProfile({
          presetId: navigation.target.presetId,
          signal: controller.signal,
        }),
        8_000,
        "Profile details",
      );
      if (version !== sequence || controller.signal.aborted) return;
      if (current.presetId !== navigation.target.presetId) {
        setError(
          "The selected profile could not be verified. Return to the conversation and select it again.",
        );
      } else if (current.status !== "active") {
        setError(
          "This profile is no longer active. Return to the conversation and choose another profile.",
        );
      } else if (current.revision !== navigation.target.expectedRevision) {
        setError(
          "This profile changed since it was selected. Return to the conversation and select it again before reviewing permissions.",
        );
      } else {
        setProfile(current);
        setEditingTools(navigation.target.mode === "tools");
      }
    } catch {
      if (version === sequence) {
        setError(
          "This profile could not be opened. It may have been removed or the connection is unavailable.",
        );
      }
    } finally {
      controller.abort();
      if (version === sequence) setLoading(false);
    }
  }

  function close() {
    if (!busy()) props.onClose();
  }

  function reviewTools() {
    const navigation = props.request;
    const operations = props.operations;
    if (!navigation || !operations || busy() || loading()) return;
    const version = ++sequence;
    active?.abort();
    const controller = (active = new AbortController());
    setProfile(undefined);
    setError(undefined);
    setLoading(true);
    void read({ ...navigation, target: { ...navigation.target, mode: "tools" } },
      operations, controller, version);
  }

  return (
    <Show when={props.request}>
        <ProfileDialog
          title={editingTools() ? "Edit run profile" : profile()?.displayName ?? "Profile details"}
          description={editingTools() ? `Review and update ${profile()?.displayName}.` : "Review access for the selected profile."}
          wizard={editingTools()}
          closeLabel="Return to conversation"
          locked={busy()}
          onClose={close}
        >
          <Show when={loading()}>
            <UiLoadingIndicator label="Opening the selected profile…" />
          </Show>
          <Show when={error()}>
            {(message) => <ProfileError message={message()} />}
          </Show>
          <Show when={profile()}>
            {(current) => (
              <Show when={editingTools()} fallback={
                <ProfileDetails
                  profile={{
                    family: "function-tools",
                    preset: current(),
                    isDefault: props.defaultPresetId === current().presetId,
                  }}
                  defaultKnown={props.defaultPresetId !== undefined}
                  functionTools={props.operations}
                  grants={props.grants}
                  agenticRunDefaults={props.agenticRunDefaults}
                  onOpenAgenticSettings={props.onOpenAgenticSettings}
                  onGrantBusyChange={setBusy}
                  onReviewTools={reviewTools}
                />
              }>
                <FunctionToolProfileEditor
                  preset={current()}
                  initialStep="tools"
                  services={props.services ?? { profiles: props.operations, remoteTools: undefined, connections: undefined }}
                  providers={props.providers}
                  memoryManagement={props.memoryManagement}
                  onSaved={(saved) => { props.onSaved?.(saved); props.onClose(); }}
                  onInspectSaved={() => (props.onInspectSaved ?? props.onClose)()}
                  onCancel={close}
                  onBusyChange={setBusy}
                />
              </Show>
            )}
          </Show>
          <Show when={!editingTools()}>
            <div class="profile-subdialog__actions">
              <button
                class="system-action"
                type="button"
                disabled={busy()}
                ref={closeButton}
                onClick={close}
              >
                Back to conversation
              </button>
            </div>
          </Show>
        </ProfileDialog>
    </Show>
  );
}
