import { Button } from "@brane-uikit";
import { For, Show } from "solid-js";

import type { PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { UiAlert } from "../../ui/UiPrimitives";
import { hasLocalPluginReleaseDifference } from "./pluginReleasePresentation";
import type {
  PluginRegistryReleaseClaim,
  PluginUpdateCheckResult,
} from "./pluginUpdateCheck";

export interface PluginUpdateFinding {
  readonly plugin: PluginLifecycleProjection;
  readonly claims: readonly PluginRegistryReleaseClaim[];
  readonly conflict: boolean;
}

export function PluginUpdateCheckPanel(props: {
  readonly result: PluginUpdateCheckResult;
  readonly findings: readonly PluginUpdateFinding[];
  readonly onReview: (
    plugin: PluginLifecycleProjection,
    origin: HTMLElement,
  ) => void;
}) {
  const higherCount = () =>
    props.findings.filter(
      (finding) =>
        !finding.conflict &&
        finding.claims.some((claim) => claim.relation === "higher"),
    ).length;
  const conflictCount = () =>
    props.findings.filter((finding) => finding.conflict).length;
  const reportedPluginCount = () =>
    new Set(props.result.claims.map((claim) => claim.pluginId)).size;

  return (
    <section
      class="plugin-update-check"
      aria-labelledby="plugin-update-check-title"
      aria-live="polite"
    >
      <header class="plugin-update-check__header">
        <div>
          <strong id="plugin-update-check-title">Update check complete</strong>
          <span>
            {checkSummary(props.result, higherCount(), conflictCount())}
          </span>
        </div>
        <span class="plugin-update-check__source-count">
          {props.result.checkedSourceCount} of {props.result.enabledSourceCount}{" "}
          enabled{" "}
          {pluralize(props.result.enabledSourceCount, "registry", "registries")}{" "}
          checked
        </span>
      </header>

      <Show when={props.result.enabledSourceCount === 0}>
        <UiAlert severity="warning">
          No enabled registry is configured. Add or enable one under Settings →
          Registries, then run this check again.
        </UiAlert>
      </Show>
      <Show when={props.result.sourceFailures.length > 0}>
        <UiAlert severity="warning">
          {props.result.sourceFailures.length}{" "}
          {pluralize(
            props.result.sourceFailures.length,
            "registry",
            "registries",
          )}{" "}
          could not complete the bounded catalog check:{" "}
          {props.result.sourceFailures
            .map(
              (failure) =>
                `${failure.sourceDisplayName} (${failure.registryId})`,
            )
            .join(", ")}
          . Their partial claims were discarded.
        </UiAlert>
      </Show>
      <Show when={props.result.uncheckedPluginCount > 0}>
        <UiAlert severity="warning">
          The bounded check covered {props.result.checkedPluginCount} of{" "}
          {props.result.installedPluginCount} installed plugins. No conclusion is
          shown for the remaining {props.result.uncheckedPluginCount}.
        </UiAlert>
      </Show>

      <Show when={props.findings.length > 0}>
        <ul class="plugin-update-check__findings">
          <For each={props.findings}>
            {(finding) => (
              <li class="plugin-update-check__finding">
                <div class="plugin-update-check__plugin">
                  <div>
                    <strong>{finding.plugin.name}</strong>
                    <code>{finding.plugin.pluginId}</code>
                  </div>
                  <Show when={finding.conflict}>
                    <span
                      class="plugin-update-check__verdict"
                      data-verdict="conflict"
                    >
                      Registry conflict
                    </span>
                  </Show>
                </div>
                <div class="plugin-update-check__claims">
                  <For each={finding.claims}>
                    {(claim) => (
                      <article class="plugin-update-check__claim">
                        <div>
                          <span
                            class="plugin-update-check__verdict"
                            data-verdict={claim.relation}
                          >
                            {releaseRelationLabel(claim)}
                          </span>
                          <span>
                            Installed v{claim.installedVersion} → advertised v
                            {claim.advertisedVersion}
                          </span>
                        </div>
                        <p>
                          {claim.source.displayName} · {claim.source.registryId}
                        </p>
                        <details>
                          <summary>Registry source identity</summary>
                          <dl>
                            <div>
                              <dt>Source</dt>
                              <dd><code>{claim.source.sourceId}</code></dd>
                            </div>
                            <div>
                              <dt>Revision</dt>
                              <dd><code>{claim.source.revision}</code></dd>
                            </div>
                            <div>
                              <dt>Identity</dt>
                              <dd><code>{claim.source.identityDigest}</code></dd>
                            </div>
                          </dl>
                        </details>
                      </article>
                    )}
                  </For>
                </div>
                <Show when={localReleaseMatchesAdvertisedVersion(finding)}>
                  <div class="plugin-update-check__local-action">
                    <span>
                      A different local source release declares the same version
                      string. Its exact manifest identity is independent from these
                      registry claims.
                    </span>
                    <Button variant="quiet"
                      class="system-action system-action--quiet"
                      type="button"
                      onClick={(event) =>
                        props.onReview(finding.plugin, event.currentTarget)
                      }
                    >
                      Review local release
                    </Button>
                  </div>
                </Show>
              </li>
            )}
          </For>
        </ul>
      </Show>

      <p class="plugin-update-check__coverage">
        {reportedPluginCount()} of {props.result.checkedPluginCount} checked
        installed plugin IDs appeared in at least one completed registry response.
      </p>
      <UiAlert severity="info">
        Registry versions are publisher-supplied metadata, not executable release
        authority. This check downloaded no plugin package, changed no lifecycle
        state, and cannot yet prove candidate compatibility or installability.
        {props.result.acquisitionUnavailableReason
          ? ` ${props.result.acquisitionUnavailableReason}`
          : ""}
      </UiAlert>
    </section>
  );
}

export function pluginUpdateFindings(
  plugins: readonly PluginLifecycleProjection[],
  result: PluginUpdateCheckResult | undefined,
): readonly PluginUpdateFinding[] {
  if (result === undefined) return [];
  const pluginsById = new Map(
    plugins.map((plugin) => [plugin.pluginId, plugin] as const),
  );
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
    const conflict = new Set(
      claims.map((claim) => claim.advertisedVersion),
    ).size > 1;
    if (!conflict && claims.every((claim) => claim.relation === "current")) {
      continue;
    }
    findings.push({
      plugin,
      claims: [...claims].sort(
        (left, right) =>
          left.source.priority - right.source.priority ||
          left.source.sourceId.localeCompare(right.source.sourceId),
      ),
      conflict,
    });
  }
  return findings.sort((left, right) =>
    left.plugin.pluginId.localeCompare(right.plugin.pluginId),
  );
}

function checkSummary(
  result: PluginUpdateCheckResult,
  higherCount: number,
  conflictCount: number,
): string {
  if (result.enabledSourceCount === 0) {
    return "No enabled registry was available.";
  }
  if (result.checkedSourceCount === 0) {
    return "No registry completed the check, so no release conclusion is available.";
  }
  const parts: string[] = [];
  parts.push(
    higherCount > 0
      ? `${higherCount} ${pluralize(higherCount, "plugin has", "plugins have")} a higher numeric version advertised`
      : "No higher numeric plugin version was advertised",
  );
  if (conflictCount > 0) {
    parts.push(
      `${conflictCount} ${pluralize(conflictCount, "plugin has", "plugins have")} conflicting registry versions`,
    );
  }
  if (result.sourceFailures.length > 0 || result.uncheckedPluginCount > 0) {
    parts.push("the result is partial");
  }
  return `${parts.join("; ")}.`;
}

function releaseRelationLabel(claim: PluginRegistryReleaseClaim): string {
  switch (claim.relation) {
    case "current":
      return "Installed version advertised";
    case "higher":
      return "Higher numeric version advertised";
    case "lower":
      return "Lower numeric version advertised";
    case "different":
      return "Different version; ordering unavailable";
  }
}

function localReleaseMatchesAdvertisedVersion(
  finding: PluginUpdateFinding,
): boolean {
  return (
    hasLocalPluginReleaseDifference(finding.plugin) &&
    finding.plugin.sourceVersion !== null &&
    finding.claims.some(
      (claim) => claim.advertisedVersion === finding.plugin.sourceVersion,
    )
  );
}

function pluralize(count: number, singular: string, plural: string): string {
  return count === 1 ? singular : plural;
}
