import { Accordion, Badge, Button, Icon } from "@brane-uikit";
import { For, Show } from "solid-js";

import type { PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiKeyValueTable } from "../../ui/UiPrimitives";
import { hasLocalPluginReleaseDifference } from "./pluginReleasePresentation";
import type { PluginRegistryReleaseClaim, PluginUpdateCheckResult } from "./pluginUpdateCheck";

export interface PluginUpdateFinding {
  readonly plugin: PluginLifecycleProjection;
  readonly claims: readonly PluginRegistryReleaseClaim[];
  readonly conflict: boolean;
}

export function pluginUpdateBadgeLabel(finding: PluginUpdateFinding | undefined): string | undefined {
  if (finding === undefined) return undefined;
  if (finding.conflict) return "Registry conflict";
  if (finding.claims.some((claim) => claim.relation === "higher")) return "New version";
  if (finding.claims.some((claim) => claim.relation === "different")) return "Review version";
  return undefined;
}

export function PluginUpdateCheckPanel(props: {
  readonly result: PluginUpdateCheckResult;
  readonly findings: readonly PluginUpdateFinding[];
  readonly onReview: (plugin: PluginLifecycleProjection, origin: HTMLElement) => void;
}) {
  const higherCount = () => props.findings.filter((finding) => pluginUpdateBadgeLabel(finding) === "New version").length;
  const conflictCount = () => props.findings.filter((finding) => finding.conflict).length;
  const reportedPluginCount = () => new Set(props.result.claims.map((claim) => claim.pluginId)).size;
  return <section class="plugin-update-check" aria-labelledby="plugin-update-check-title" aria-live="polite">
    <header class="plugin-update-check__header">
      <div>
        <strong id="plugin-update-check-title">Update check complete</strong>
        <span>{checkSummary(props.result, higherCount(), conflictCount())}</span>
      </div>
      <span class="plugin-update-check__source-count">
        {props.result.checkedSourceCount} of {props.result.enabledSourceCount} enabled {pluralize(props.result.enabledSourceCount, "registry", "registries")} checked
      </span>
    </header>
    <Show when={props.result.enabledSourceCount === 0}>
      <UiAlert severity="warning">Add or enable a registry under Settings → Registries, then check again.</UiAlert>
    </Show>
    <Show when={props.result.sourceFailures.length > 0}>
      <UiAlert severity="warning">
        Could not check {props.result.sourceFailures.map((failure) => failure.sourceDisplayName).join(", ")}. Check again when these registries are available.
      </UiAlert>
    </Show>
    <Show when={props.result.uncheckedPluginCount > 0}>
      <UiAlert severity="warning">
        This check covered {props.result.checkedPluginCount} of {props.result.installedPluginCount} installed plugins. The remaining {props.result.uncheckedPluginCount} have not been checked.
      </UiAlert>
    </Show>
    <Accordion class="br-accordion" collapsible>
      <Accordion.Item class="br-accordion__item" value="results">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Registry check details<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <p class="plugin-update-check__coverage">
            Registries listed {reportedPluginCount()} of {props.result.checkedPluginCount} checked plugins. An unlisted plugin has no registry update information.
          </p>
          <For each={props.findings}>{(finding) => <article class="plugin-update-check__finding">
            <strong>{finding.plugin.name}</strong>
            <PluginUpdateFindingDetails finding={finding} />
            <Button variant="quiet" onClick={(event) => props.onReview(finding.plugin, event.currentTarget)}>Review plugin</Button>
          </article>}</For>
          <p>Registry versions describe published releases. This check does not download or install them; installation uses a separately reviewed local release.</p>
          <Show when={props.result.acquisitionUnavailableReason}><p>{props.result.acquisitionUnavailableReason}</p></Show>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
  </section>;
}

export function PluginUpdateFindingDetails(props: { readonly finding: PluginUpdateFinding }) {
  const badge = () => pluginUpdateBadgeLabel(props.finding);
  const localMatch = () => hasLocalPluginReleaseDifference(props.finding.plugin)
    && props.finding.claims.some((claim) => claim.advertisedVersion === props.finding.plugin.sourceVersion);
  return <section aria-label="Plugin update status">
    <Show when={badge()}>{(label) => <Badge class="br-badge" data-tone={props.finding.conflict ? "danger" : "accent"}>{label()}</Badge>}</Show>
    <For each={props.finding.claims}>{(claim) => <p>
      {releaseRelationLabel(claim)}: installed v{claim.installedVersion}; registry v{claim.advertisedVersion}. {claim.source.displayName}.
    </p>}</For>
    <Show when={!badge()}><p>Your installed version is newer than this registry's published version. No downgrade is needed.</p></Show>
    <Show when={badge() === "New version"}>
      <p>{localMatch()
        ? "A local release with this version is available. Review its details, then choose Replace release below. Matching version labels alone do not verify that the releases are identical."
        : "This release is listed in the registry, but is not available from a configured local source. Registry downloads are not supported yet; no update has been installed."}</p>
    </Show>
    <Show when={props.finding.conflict}><p>Registries report different versions. Review each source before choosing a local release.</p></Show>
    <Accordion class="br-accordion" collapsible>
      <Accordion.Item class="br-accordion__item" value="sources">
        <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">Registry source identities<Icon name="plus" /></Accordion.Trigger></Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <UiKeyValueTable label="Registry source identities" compact>
            <For each={props.finding.claims}>{(claim) => <tr><th scope="row">{claim.source.displayName}</th><td>
              <code>{claim.source.registryId}</code><br />Source: <code>{claim.source.sourceId}</code><br />Revision: <code>{claim.source.revision}</code><br />Identity: <code>{claim.source.identityDigest}</code>
            </td></tr>}</For>
          </UiKeyValueTable>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
  </section>;
}

export function pluginUpdateFindings(
  plugins: readonly PluginLifecycleProjection[],
  result: PluginUpdateCheckResult | undefined,
): readonly PluginUpdateFinding[] {
  if (result === undefined) return [];
  const pluginsById = new Map(plugins.map((plugin) => [plugin.pluginId, plugin] as const));
  const claimsById = new Map<string, PluginRegistryReleaseClaim[]>();
  for (const claim of result.claims) {
    const current = claimsById.get(claim.pluginId) ?? [];
    current.push(claim);
    claimsById.set(claim.pluginId, current);
  }
  const findings: PluginUpdateFinding[] = [];
  for (const [pluginId, claims] of claimsById) {
    const plugin = pluginsById.get(pluginId);
    if (plugin === undefined) continue;
    const conflict = new Set(claims.map((claim) => claim.advertisedVersion)).size > 1;
    if (!conflict && claims.every((claim) => claim.relation === "current")) continue;
    findings.push({ plugin, claims: [...claims].sort((left, right) => left.source.priority - right.source.priority || left.source.sourceId.localeCompare(right.source.sourceId)), conflict });
  }
  return findings.sort((left, right) => left.plugin.pluginId.localeCompare(right.plugin.pluginId));
}

function checkSummary(result: PluginUpdateCheckResult, higherCount: number, conflictCount: number): string {
  if (result.enabledSourceCount === 0) return "No enabled registry was available.";
  if (result.checkedSourceCount === 0) return "No registry completed the check. Update availability is unknown.";
  const parts = [higherCount > 0
    ? `${higherCount} ${pluralize(higherCount, "plugin has", "plugins have")} a new version listed. Open its card to review`
    : conflictCount > 0 ? "Registry versions need review" : "No newer versions found in the checked registries"];
  if (conflictCount > 0) parts.push(`${conflictCount} ${pluralize(conflictCount, "plugin needs", "plugins need")} registry review`);
  if (result.sourceFailures.length > 0 || result.uncheckedPluginCount > 0) parts.push("the result is partial");
  return `${parts.join("; ")}.`;
}

function releaseRelationLabel(claim: PluginRegistryReleaseClaim): string {
  switch (claim.relation) {
    case "current": return "Same version";
    case "higher": return "New version";
    case "lower": return "Installed version is newer";
    case "different": return "Different version; comparison unavailable";
  }
}

function pluralize(count: number, singular: string, plural: string): string {
  return count === 1 ? singular : plural;
}
