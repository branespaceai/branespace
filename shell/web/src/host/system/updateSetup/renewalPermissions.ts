import type { RenewedDestination, UpdatePermissionEntry, UpdatePermissionRequirement, UpdatePermissionReview } from "../../../contracts/plugins/updateSetup";
import { modelEffectMismatch } from "../../../bridge/functionTools/authority/functionToolGrantResponses";
import { renewingGateway, type ProfileRenewal } from "./profileRenewal";

type Entry = UpdatePermissionEntry;
type Versions = ReadonlyMap<string, RenewedDestination>;

// Owner reviews are tied to the saved revision. A fresh handle can only cover
// the exact destinations and flows disclosed before the user clicked Approve.
export function checkedRenewals(entries: readonly Entry[], review: UpdatePermissionReview,
  plans: ReadonlyMap<string, ProfileRenewal>, versions: Versions) {
  return entries.every(old => {
    const matches = review.entries.filter(row => row.ownerKey === old.ownerKey);
    const row = matches[0];
    if (matches.length !== 1 || !row || row.state === "needs_attention" || row.displayName !== old.displayName ||
      row.ownerKind !== old.ownerKind || row.target.kind !== old.target.kind || row.target.family !== old.target.family ||
      row.target.profileId !== old.target.profileId || row.requirements.some(r => r.grantStatus === "revoked")) return false;
    if (row.ownerKind === "routing_profile") return sameRouter(old, row, versions, review);
    const plan = plans.get(old.ownerKey), saved = versions.get(old.ownerKey);
    return plan && row.target.profileRevision === (saved?.revision ?? plan.profile.revision) &&
      row.reasonCode === null && (row.state === "ready" || sameAgent(plan, row.requirements));
  });
}

function sameAgent(plan: ProfileRenewal, rows: readonly UpdatePermissionRequirement[]) {
  const profile = plan.profile;
  const agent = profile.agentProviderPluginId;
  const model = profile.modelProviderId + ":" + profile.modelId;
  const pending = rows.filter(r => r.grantStatus !== "active");
  function match(capability: string, recipient: string, risk: string, hasEffect: (row: UpdatePermissionRequirement) => boolean,
    egress: string, caller = agent, tool?: string) {
    const i = pending.findIndex(r => r.capabilityName === capability && r.callerPluginId === caller &&
      r.recipient === recipient && r.riskClass === risk && hasEffect(r) && r.dataEgressClass === egress &&
      (!tool || r.disclosures[0] === tool));
    if (i !== -1) pending.splice(i, 1);
  }
  // One model grant for definitions and one for the profile's conversation context.
  for (let i = 0; i < 2; i++) match("model.infer", model, "high", r => !modelEffectMismatch(r), plan.modelEgress);
  if (profile.compactionProviderId && profile.compactionProviderPluginId) {
    match("context.compact", profile.compactionProviderId, "high", r => r.effectClass === "private_context_retention", "none");
  }
  for (const tool of profile.functionToolBindings) {
    const remote = tool.sourceClass === "remote_mcp";
    const destination = remote ? plan.catalogs.find(c => c.sourceId === tool.sourceId &&
      c.connectionId === tool.connectionId)?.access.endpoint : tool.providerId;
    if (!destination) return false;
    const sameEffect = (row: UpdatePermissionRequirement) => row.effectClass === tool.effectClass;
    match("agent.run.tool_use", destination, "critical", sameEffect, tool.dataEgressClass, agent, tool.publicName);
    if (remote && renewingGateway(plan)) match("mcp.tool.invoke", destination, "critical", sameEffect, tool.dataEgressClass, agent, tool.publicName);
  }
  // Existing local tool, computer, memory and native grants are independent.
  // Never pick up new access to any of them from a gateway renewal.
  return pending.length === 0;
}

function sameRouter(old: Entry, row: Entry, versions: Versions, review: UpdatePermissionReview) {
  const targets = old.routingDestinations ?? [];
  if (old.target.profileRevision !== row.target.profileRevision || !targets.length ||
    targets.length !== row.routingDestinations?.length || row.requirements.length !== old.requirements.length ||
    (row.state === "eligible" && row.reasonCode !== "routing_profile_renewal")) return false;
  return targets.every((target, i) => {
    const saved = [...versions.values()].find(s => s.profileId === target.profileId && s.previousRevision === target.profileRevision);
    const current = row.routingDestinations![i];
    return current && target.family === current.family && target.profileId === current.profileId &&
      current.profileRevision === (saved?.revision ?? target.profileRevision);
  }) && old.requirements.every((before, i) => {
    const after = row.requirements[i]!;
    if (before.capabilityName !== after.capabilityName || before.callerPluginId !== after.callerPluginId ||
      before.recipient !== after.recipient || before.riskClass !== after.riskClass ||
      before.dataEgressClass !== after.dataEgressClass || before.effectClass !== after.effectClass) return false;
    if (before.capabilityName === "profile.route") {
      // Only a revision update can add one save notice to the destination list.
      const offset = Number(!!row.reasonCode) - Number(!!old.reasonCode);
      return after.disclosures.length === before.disclosures.length + offset && targets.every((_, j) =>
        before.disclosures.at(j - targets.length)?.replace(/^(Destination|Update) /, "") ===
        after.disclosures.at(j - targets.length)?.replace(/^(Destination|Update) /, ""));
    }
    if (before.disclosures.length !== after.disclosures.length || before.disclosures.some((d, j) => after.disclosures[j] !== d)) return false;
    if (before.authorityScopeDigest === after.authorityScopeDigest)
      return before.grantStatus !== "active" || after.grantStatus === "active";
    return after.capabilityName === "context.compact" && after.riskClass === "high" && after.dataEgressClass === "none" &&
      after.effectClass === "private_context_retention" && (after.disclosures[0] === old.displayName ||
        review.entries.some(agent => versions.get(agent.ownerKey)?.revision === agent.target.profileRevision &&
          agent.requirements.some(r => r.capabilityName === after.capabilityName && r.authorityScopeDigest === after.authorityScopeDigest)));
  });
}
