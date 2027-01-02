import { Button } from "@brane-uikit";
import { Show, createSignal, onCleanup } from "solid-js";
import { Portal } from "solid-js/web";
import type { RunProfile } from "./SystemRunProfilesPanel";
import type { SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import type { FunctionToolProfile, FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import type { AgenticHostOperations } from "../../../../contracts/agents/agentic";
import type { FunctionToolCatalogReadinessError, FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";
import { withDeadline } from "../../../../composition/lifecycle";
import { shortIdentity } from "../catalog/SystemProfilePresentation";
import type { ProfileReasoningOperations } from "../../../../contracts/onboarding/onboarding";
import { ProfileReasoningEffort } from "../configuration/ProfileReasoningEffort";
import { ProfileDisclosure } from "../configuration/ProfileControls";
import { BasicProfileAccess } from "./BasicProfileAccess";
import { AgentProfileAccess } from "./AgentProfileAccess";
import { FunctionToolProfileTools } from "../functionTools/FunctionToolProfileTools";
import { FunctionToolGrantPanel } from "../../../permissions/FunctionToolGrantPanel";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { needsToolAccessCheck, type ToolProfileAccess } from "./toolProfileAvailability";

export function profileStatus(profile: RunProfile, access?: ToolProfileAccess, providerUpdate?: PluginLifecycleProjection) {
  if (providerUpdate) return {
    label: "Provider update needed", state: "provider_update", action: "Review plugin update",
    message: `Update ${providerUpdate.name} from ${providerUpdate.lifecycleVersion} to ${providerUpdate.sourceVersion} in Plugins to restore this profile’s provider.`,
  };
  const { availability } = profile.preset;
  if (profile.family === "function-tools" && needsToolAccessCheck(profile.preset)) {
    switch (access?.state) {
      case "available":
        return { label: "Available", state: "available", help: "This profile passed its last access check. Branespace checks access again when you start a run." };
      case "reload_shell":
      case "on_demand": {
        const pending = access.state === "on_demand" ? access.lastReviewedPending : null;
        const message = access.state === "reload_shell" ? "Reload this page to use the updated profile checks."
          : "Restart the updated Core to check access automatically.";
        if (pending === null) return { label: "Check on demand", state: "on_demand", action: "Check permissions", message, caption: message };
        return { label: "Needs permission", state: "needs_permission", caption: "At last review",
          action: `Review ${pending} ${pending === 1 ? "permission" : "permissions"}`, message };
      }
      case "needs_permission":
        return { label: "Needs permission", state: "needs_permission",
          action: access.count ? `Review ${access.count} ${access.count === 1 ? "permission" : "permissions"}` : "Review permissions",
          message: access.count ? `${access.count} ${access.count === 1 ? "permission needs" : "permissions need"} your approval.` : "Allow the required permissions to use this profile." };
      case "tools_changed":
        return { label: "Tools changed", state: "tools_changed", action: "Review tools",
          message: "Review and save the tool selections for this profile." };
      case "catalog_expired":
        return { label: "Tool list expired", state: "catalog_expired", action: "Check tools",
          message: "Refresh the connected tools to check this profile’s access." };
      case "checking":
        return { label: "Checking access…", state: "checking", help: "Checking the selected tools and required permissions." };
      default:
        return { label: "Access unverified", state: "unknown", action: "Check access",
          message: "Check this profile’s tools and permissions to see whether it can run." };
    }
  }
  if (availability === "available")
    return { label: "Available", state: "available", message: undefined,
      help: "The configured providers are available. Open profile details to review permissions." };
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

export function ProfileDetails(props: {
  readonly profile: RunProfile;
  readonly providerUpdate?: PluginLifecycleProjection;
  readonly onOpenPlugin?: (pluginId: string) => void;
  readonly toolAccess?: ToolProfileAccess;
  readonly checkAccessOnOpen?: boolean;
  readonly profileReasoning?: ProfileReasoningOperations;
  readonly agenticHost?: AgenticHostOperations;
  readonly functionTools?: FunctionToolProfileOperations;
  readonly grants?: FunctionToolGrantOperations;
  readonly onGrantBusyChange?: (busy: boolean) => void;
  readonly onPermissionsChanged?: () => void;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenRunControls?: () => void;
  readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void;
  readonly onReviewTools?: () => void;
  readonly reviewAfterSave?: boolean;
  readonly defaultKnown?: boolean;
  readonly grantActionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly returnLabel?: string;
  readonly onAccessReview?: (review: ProfileAccessReview) => void;
  readonly basicInputScope?: "text" | "text_and_files";
}) {
  const [setupError, setSetupError] = createSignal<string>();
  const [startedGrant, setStartedGrant] = createSignal<string>();
  const reviewKey = () => `${props.profile.preset.presetId}/${props.profile.preset.revision}`;
  const grantStarted = () => setStartedGrant(reviewKey());
  function grantBusyChanged(busy: boolean) {
    if (busy) grantStarted();
    props.onGrantBusyChange?.(busy);
  }
  // A plugin refresh must not interrupt a grant or hide its outcome.
  const providerUpdate = () => startedGrant() === reviewKey() ? undefined : props.providerUpdate;
  let setupSequence = 0;
  let setupRequest: AbortController | undefined;
  onCleanup(() => {
    setupSequence += 1;
    setupRequest?.abort();
    // Recheck the open composer even if a grant's confirmation was lost.
    if (startedGrant()) props.onPermissionsChanged?.();
  });
  async function openConnectionTools(target: NonNullable<FunctionToolCatalogReadinessError["target"]>) {
    const profile = props.profile;
    const operations = props.functionTools;
    if (profile.family !== "function-tools" || !operations || !props.onOpenConnectionTools) return;
    const expected = ++setupSequence;
    setupRequest?.abort();
    const active = (setupRequest = new AbortController());
    setSetupError(undefined);
    try {
      const current = await withDeadline(operations.inspectFunctionToolProfile({ presetId: profile.preset.presetId, signal: active.signal }), 8_000, "Profile details");
      if (expected !== setupSequence || active.signal.aborted || props.profile.preset !== profile.preset || props.functionTools !== operations) return;
      if (current.presetId !== profile.preset.presetId || current.revision !== profile.preset.revision || current.status !== "active" ||
          !current.functionToolBindings.some(tool => tool.sourceClass === "remote_mcp" && tool.sourceId === target.sourceId &&
            tool.connectionId === target.connectionId)) {
        setSetupError("This profile changed. Close its details and review the current profile before opening connection setup.");
        return;
      }
      props.onOpenConnectionTools?.(target);
    } catch {
      if (expected === setupSequence && props.profile.preset === profile.preset) setSetupError("The selected profile could not be verified. Review its current details before opening connection setup.");
    } finally { active.abort(); }
  }
  const preset = () => props.profile.preset;
  const [reviewedAccess, setReviewedAccess] = createSignal<ProfileAccessReview>();
  function reportAccess(review: ProfileAccessReview) {
    // The initial idle grant panel has no newer observation than the inventory.
    if (review.state !== "not_reviewed" || reviewedAccess()) setReviewedAccess(review);
    props.onAccessReview?.(review);
  }
  const status = () => {
    const review = reviewedAccess();
    if (review?.scope !== "profile" || review.presetId !== preset().presetId || review.presetRevision !== preset().revision)
      return profileStatus(props.profile, props.toolAccess, providerUpdate());
    const state = review.state === "allowed" ? "available" : review.state === "needs_permission" ? "needs_permission"
      : review.state === "checking" ? "checking" : "unknown";
    return profileStatus(props.profile, { state }, providerUpdate());
  };
  const UpdateActions = () => <div class="profile-subdialog__actions">
    <Show when={props.onReturn}><Button variant="quiet" onClick={props.onReturn}>{props.returnLabel ?? "Done"}</Button></Show>
    <Show when={props.onOpenPlugin && providerUpdate()}>{plugin =>
      <Button variant="primary" onClick={() => props.onOpenPlugin?.(plugin().pluginId)}>Review plugin update</Button>
    }</Show>
  </div>;
  const Details = () => <>
      <UiKeyValueTable label="Profile details" compact>
        <tr><th scope="row">Family</th><td>{familyLabel(props.profile.family)}</td></tr>
        <tr><th scope="row">Status</th><td>{status().label}</td></tr>
        <Show when={props.defaultKnown !== false}>
          <tr><th scope="row">Family default</th><td>{props.profile.isDefault ? "Yes" : "No"}</td></tr>
        </Show>
        <tr><th scope="row">Model</th><td>{preset().modelId}</td></tr>
        <Show when={props.profile.family !== "model-only"}>
          <tr><th scope="row">Memory</th><td>
              {props.profile.family !== "model-only" &&
              props.profile.preset.memoryMode === "bound"
                ? `Collection · ${props.profile.preset.memoryScopeId}`
                : "Off"}
            </td></tr>
          <Show when={props.profile.family !== "function-tools"}><tr><th scope="row">Computer</th><td>
              {props.profile.family !== "model-only"
                ? shortIdentity(computerProfileIdentity(props.profile.preset))
                : "—"}
            </td></tr></Show>
        </Show>
      </UiKeyValueTable>
      <Show when={!providerUpdate() && status().message}>
        {(message) => (
          <UiAlert severity="warning">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={props.profile.family !== "function-tools" && profileHasNativeToolBindings(props.profile)}>
        <p class="profile-wizard__hint">Native-tool bindings are preserved when you save profile edits.</p>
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
      <ProfileDisclosure title="Technical identifiers" class="profile-technical-details">
        <UiKeyValueTable label="Technical identifiers" compact>
          <tr><th scope="row">Profile ID</th><td>{preset().presetId}</td></tr>
          <tr><th scope="row">Agent provider</th><td>{preset().agentProviderId}</td></tr>
          <tr><th scope="row">Agent plugin</th><td>{preset().agentProviderPluginId}</td></tr>
          <tr><th scope="row">Model provider</th><td>{preset().modelProviderId}</td></tr>
          <tr><th scope="row">Model plugin</th><td>{preset().modelProviderPluginId}</td></tr>
          <tr><th scope="row">Revision</th><td>{preset().revision}</td></tr>
          <Show when={preset().availabilityReason}>
            {(reason) => <tr><th scope="row">Status reason</th><td>{reason()}</td></tr>}
          </Show>
          <Show when={props.profile.family === "function-tools" ? props.profile.preset : undefined}>
            {(profile) => <tr><th scope="row">Computer selection</th><td>{computerProfileIdentity(profile())}</td></tr>}
          </Show>
        </UiKeyValueTable>
      </ProfileDisclosure>
  </>;
  return (
    <div class="profile-details">
      <Show when={props.profileReasoning}>{operations =>
        <ProfileReasoningEffort operations={operations()} scope={{ family: props.profile.family, profileId: props.profile.preset.presetId, revision: props.profile.preset.revision }} />
      }</Show>
      <Show when={!providerUpdate()} fallback={<>
        <UiAlert severity="warning">{status().message}</UiAlert>
        <Show when={props.grantActionHost} fallback={<UpdateActions />}>{host => <Portal mount={host()}><UpdateActions /></Portal>}</Show>
      </>}>
        <Show when={props.profile.family === "model-only" ? props.profile.preset : undefined}>{profile => <BasicProfileAccess profile={profile()} host={props.agenticHost} onBusyChange={props.onGrantBusyChange} onGrantStart={grantStarted} onAccessReview={props.onAccessReview}
          actionHost={props.grantActionHost} onReturn={props.onReturn} returnLabel={props.returnLabel} inputScope={props.basicInputScope} />}</Show>
        <Show when={props.profile.family === "sequential" ? props.profile.preset : undefined}>{profile => <AgentProfileAccess profile={profile()} host={props.agenticHost} onBusyChange={props.onGrantBusyChange} onGrantStart={grantStarted} onAccessReview={props.onAccessReview}
          actionHost={props.grantActionHost} onReturn={props.onReturn} returnLabel={props.returnLabel} />}</Show>
        <Show when={setupError()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
        <Show when={props.profile.family === "function-tools" ? props.profile.preset : undefined}>
          {(profile) => (
            <FunctionToolGrantPanel
              profile={profile()}
              operations={props.grants}
              runControls={props.runControls}
              onOpenRunControls={props.onOpenRunControls}
              onReviewTools={props.onReviewTools}
              reviewAfterSave={props.reviewAfterSave}
              checkAccessOnOpen={props.checkAccessOnOpen}
              availableAtLastCheck={!reviewedAccess() && props.toolAccess?.state === "available"}
              onOpenConnectionTools={props.onOpenConnectionTools ? openConnectionTools : undefined}
              onBusyChange={grantBusyChanged}
              actionHost={props.grantActionHost}
              onReturn={props.onReturn}
              returnLabel={props.returnLabel}
              onAccessReview={reportAccess}
            />
          )}
        </Show>
      </Show>
      <Show when={props.onReturn} fallback={<Details />}>
        <ProfileDisclosure title="Profile details"><Details /></ProfileDisclosure>
      </Show>
    </div>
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

export function familyLabel(family: RunProfile["family"]): string {
  return family === "model-only" ? "Basic Inference" : "Agent";
}

export function familyDefaultLabel(family: RunProfile["family"]): string {
  return family === "model-only"
    ? "Default for Basic Inference"
    : "Default for Agent runs";
}
