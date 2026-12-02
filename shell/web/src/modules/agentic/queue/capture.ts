import type { PendingInputCommand } from "../../../contracts/agents/pendingInputs";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import { FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import type { ArtifactCompositionController } from "../artifacts/composition/composition";
import type { ProfileSelectionController } from "../profiles/selection";
import { waitForRunControls } from "../turns/submission";
import { BASIC_FAMILY } from "../profiles/basicAuthority";

export async function captureQueuedPrompt(options: {
  profiles: ProfileSelectionController; artifacts: ArtifactCompositionController;
  runControls: RunRequestControlsSource | undefined; text: string; signal: AbortSignal;
}): Promise<PendingInputCommand> {
  const { profiles, artifacts, runControls, signal, text } = options;
  const routing = profiles.routing.selected, profile = profiles.selectedProfile;
  const basic = !routing && profile?.preset.family === BASIC_FAMILY ? profile.preset : undefined;
  if ((!basic && !runControls) || (!routing && !profile)) throw new Error("Choose an available profile and Run controls.");
  if (!routing && !basic && profile && !await profiles.confirmShellForSend(profile, signal))
    throw new Error("Review this Agent’s computer selection before queueing a message.");
  const snapshot = !basic && runControls ? await waitForRunControls(runControls, signal) : undefined;
  if (signal.aborted || routing !== profiles.routing.selected || profile !== profiles.selectedProfile)
    throw new Error("The profile changed while capturing this prompt.");
  const attachments = artifacts.submissionAttachments().map((a, index) => ({ position: index + 1, artifact_id: a.artifactId,
    artifact_version_id: a.versionId, content_object_id: a.contentObjectId,
    display_name: a.displayName, media_type: a.mediaType, size_bytes: a.contentSizeBytes }));
  const common = { goal: [{ type: "text", text }], attachments, attachment_egress_confirmed: attachments.length > 0 };
  const identity = { input_id: crypto.randomUUID(), mode: "queue" as const };
  if (basic) {
    if (!profiles.currentAuthorityIsActive()) throw new Error("Review this profile’s model and conversation access before queueing.");
    return { ...identity, family: "ordinary", submission: { ...common, preset_id: basic.presetId,
      preset_revision: basic.revision, model_id: basic.modelId } };
  }
  if (!snapshot) throw new Error("Choose an available profile and Run controls.");
  const controls = { computer_allowance: snapshot.controls.computerAllowance,
    delegation_lifetime_seconds: snapshot.controls.delegationLifetimeSeconds };
  const construction = snapshot.controls.responseOperators === null ? {} : { response_construction: {
    schema_id: "agent.run.sequential.response_construction_selection.v1", schema_version: 1,
    operator_provider_ids: [...snapshot.controls.responseOperators] } };
  if (routing) return { ...identity, family: "routing", submission: { ...common, ...controls, ...construction,
    router_profile_id: routing.profileId, expected_revision: routing.revision } };
  if (profile!.preset.family === FUNCTION_TOOL_FAMILY) {
    const selection = await profiles.toolProfiles?.prepareForRun(signal);
    if (!selection || !profiles.selectedProfileMatches(profile!)) throw new Error("Review this profile’s tool access before queueing.");
    return { ...identity, family: "function_tools", submission: { ...common, ...controls, ...construction,
      preset_id: selection.presetId, expected_revision: selection.presetRevision,
      read_requests: (selection.readRequests ?? []).map(r => ({ binding_id: r.bindingId,
        maximum_call_count: r.maximumCallCount, arguments: r.arguments })) } };
  }
  const companion = profile!.companion;
  if (!companion) throw new Error("The selected conversation profile is unavailable.");
  return { ...identity, family: "ordinary", submission: { ...common, preset_id: companion.presetId,
    preset_revision: companion.revision, sequential_preset_id: profile!.preset.presetId,
    sequential_preset_revision: profile!.preset.revision, model_id: profiles.selectedModelId,
    run_defaults: { ...controls, response_operators: snapshot.controls.responseOperators } } };
}
