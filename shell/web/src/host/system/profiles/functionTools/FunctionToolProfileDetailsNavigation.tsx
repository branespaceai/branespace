import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";

import { withDeadline } from "../../../../composition/lifecycle";
import type { FunctionToolCatalogReadinessError, FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import {
  TEXT_FUNCTION_TOOLS,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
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
  readonly nativeToolOperations?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility" | "reviewFunctionModel" | "checkFunctionModel" | "profileReasoning">;
  readonly providers?: AgenticProviderCatalog;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly onSaved?: (profile: FunctionToolProfile) => void;
  readonly onReviewFinished?: () => void;
  readonly onInspectSaved?: () => void;
  readonly defaultPresetId?: string | null;
  readonly providerUpdateFor?: (profile: FunctionToolProfile) => PluginLifecycleProjection | undefined;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenRunControls?: () => void;
  readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void;
  readonly onClose: () => void;
}) {
  const [profile, setProfile] = createSignal<FunctionToolProfile>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [busy, setBusy] = createSignal(false);
  const [editorStep, setEditorStep] = createSignal<"tools" | "file-input">();
  const [reviewAfterSave, setReviewAfterSave] = createSignal(false);
  const [actionHost, setActionHost] = createSignal<HTMLDivElement>();
  let active: AbortController | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let sequence = 0;
  let savedDuringReview = false;

  createEffect(() => {
    const navigation = props.request;
    const operations = props.operations;
    const version = ++sequence;
    active?.abort();
    active = undefined;
    setProfile(undefined);
    setError(undefined);
    setLoading(false);
    setEditorStep(undefined);
    setReviewAfterSave(false);
    savedDuringReview = false;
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
      !Number.isSafeInteger(target.computerAllowance) ||
      target.computerAllowance < 1 ||
      !Number.isSafeInteger(target.delegationLifetimeSeconds) ||
      target.delegationLifetimeSeconds < 1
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
      } else if (navigation.target.catalogTarget) {
        const target = navigation.target.catalogTarget;
        if (!props.onOpenConnectionTools || !current.functionToolBindings.some(tool => tool.sourceClass === "remote_mcp" && tool.sourceId === target.sourceId &&
            tool.connectionId === target.connectionId)) {
          setError("The requested tool connection is no longer selected in this profile. Return to the conversation and review its current tools.");
          return;
        }
        props.onOpenConnectionTools(target);
      } else {
        setProfile(current);
        setEditorStep(navigation.target.mode === "file-input" && current.executionProfile !== TEXT_FUNCTION_TOOLS
          ? undefined : navigation.target.mode);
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
    if (busy()) return;
    if (savedDuringReview) props.onReviewFinished?.();
    props.onClose();
  }

  function reviewTools() {
    const navigation = props.request;
    const operations = props.operations;
    const current = profile();
    if (!navigation || !operations || !current || busy() || loading()) return;
    const version = ++sequence;
    active?.abort();
    const controller = (active = new AbortController());
    setProfile(undefined);
    setReviewAfterSave(false);
    setError(undefined);
    setLoading(true);
    void read({ ...navigation, target: { ...navigation.target, expectedRevision: current.revision, mode: "tools" } },
      operations, controller, version);
  }

  function savedTools(saved: FunctionToolProfile) {
    if (!props.request || saved.presetId !== profile()?.presetId || saved.status !== "active") return;
    setProfile(saved);
    savedDuringReview = true;
    setReviewAfterSave(true);
    setEditorStep(undefined);
    props.onSaved?.(saved);
  }

  return (
    <Show when={props.request}>
        <ProfileDialog
          title={editorStep() ? "Edit run profile" : profile()?.displayName ?? "Profile details"}
          description={editorStep() ? `Review and update ${profile()?.displayName}.` : "Review access for the selected profile."}
          wizard={!!editorStep()}
          size={editorStep() === "file-input" ? "medium" : undefined}
          closeLabel="Return to conversation"
          locked={busy()}
          onClose={close}
          footer={<Show when={!editorStep()}>
            <div class="profile-access-footer" ref={setActionHost}>
              <Show when={!profile()}>
                <Button variant="secondary" type="button" ref={closeButton} disabled={busy()} onClick={close}>
                  Back to conversation
                </Button>
              </Show>
            </div>
          </Show>}
        >
          <Show when={loading()}>
            <UiLoadingIndicator label="Opening the selected profile…" />
          </Show>
          <Show when={error()}>
            {(message) => <ProfileError message={message()} />}
          </Show>
          <Show when={profile()}>
            {(current) => (
              <Show when={editorStep()} fallback={
                <ProfileDetails
                  providerUpdate={props.providerUpdateFor?.(current())}
                  profile={{
                    family: "function-tools",
                    preset: current(),
                    isDefault: props.defaultPresetId === current().presetId,
                  }}
                  profileReasoning={props.nativeToolOperations?.profileReasoning}
                  defaultKnown={props.defaultPresetId !== undefined}
                  functionTools={props.operations}
                  grants={props.grants}
                  runControls={props.runControls}
                  onOpenRunControls={props.onOpenRunControls}
                  onOpenConnectionTools={props.onOpenConnectionTools}
                  onGrantBusyChange={setBusy}
                  onReviewTools={reviewTools}
                  reviewAfterSave={reviewAfterSave()}
                  grantActionHost={actionHost()}
                  onReturn={close}
                />
              }>
                <FunctionToolProfileEditor
                  preset={current()}
                  initialStep={editorStep()}
                  reviewPermissionsAfterSave
                  services={props.services ?? { profiles: props.operations, remoteTools: undefined, connections: undefined }}
                  nativeToolOperations={props.nativeToolOperations}
                  providers={props.providers}
                  memoryManagement={props.memoryManagement}
                  onSaved={savedTools}
                  onInspectSaved={() => (props.onInspectSaved ?? props.onClose)()}
                  onCancel={close}
                  onBusyChange={setBusy}
                />
              </Show>
            )}
          </Show>
        </ProfileDialog>
    </Show>
  );
}
