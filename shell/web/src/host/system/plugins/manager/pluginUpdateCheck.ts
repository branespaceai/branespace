import type {
  PluginRegistryCatalogItem,
  PluginRegistryOperations,
  PluginRegistrySource,
} from "../../../../contracts/plugins/pluginRegistry";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";

const MAX_INSTALLED_PLUGIN_CHECKS = 128;
const MAX_TOTAL_CATALOG_QUERIES = 256;
const MAX_REGISTRY_QUERY_BYTES = 128;

export type RegistryReleaseRelation =
  | "current"
  | "higher"
  | "lower"
  | "different";

export interface PluginRegistryReleaseClaim {
  readonly pluginId: string;
  readonly installedVersion: string;
  readonly advertisedVersion: string;
  readonly relation: RegistryReleaseRelation;
  readonly item: PluginRegistryCatalogItem;
  readonly source: PluginRegistrySource;
}

export interface PluginRegistryCheckFailure {
  readonly sourceId: string;
  readonly registryId: string;
  readonly sourceDisplayName: string;
}

export interface PluginUpdateCheckResult {
  readonly enabledSourceCount: number;
  readonly checkedSourceCount: number;
  readonly installedPluginCount: number;
  readonly checkedPluginCount: number;
  readonly uncheckedPluginCount: number;
  readonly acquisitionUnavailableReason: string;
  readonly claims: readonly PluginRegistryReleaseClaim[];
  readonly sourceFailures: readonly PluginRegistryCheckFailure[];
}

export async function checkInstalledPluginRegistryReleases(input: {
  readonly operations: PluginRegistryOperations;
  readonly plugins: readonly PluginLifecycleProjection[];
  readonly signal?: AbortSignal;
}): Promise<PluginUpdateCheckResult> {
  const listing = await input.operations.listPluginRegistries({
    signal: input.signal,
  });
  const sources = [...listing.sources]
    .filter(
      (source) => source.status === "active" && source.enabled === true,
    )
    .sort(compareRegistrySources);
  const installedPlugins = input.plugins
    .filter(
      (plugin): plugin is PluginLifecycleProjection & {
        readonly lifecycleVersion: string;
      } => plugin.installed === true && plugin.lifecycleVersion !== null,
    )
    .sort((left, right) => left.pluginId.localeCompare(right.pluginId));
  const queryablePlugins = installedPlugins.filter(
    (plugin) =>
      new TextEncoder().encode(plugin.pluginId).byteLength <=
      MAX_REGISTRY_QUERY_BYTES,
  );
  const perSourceLimit =
    sources.length === 0
      ? MAX_INSTALLED_PLUGIN_CHECKS
      : Math.floor(MAX_TOTAL_CATALOG_QUERIES / sources.length);
  const checkedPlugins = queryablePlugins.slice(
    0,
    Math.min(MAX_INSTALLED_PLUGIN_CHECKS, perSourceLimit),
  );
  const claims: PluginRegistryReleaseClaim[] = [];
  const sourceFailures: PluginRegistryCheckFailure[] = [];

  for (const source of sources) {
    const sourceClaims: PluginRegistryReleaseClaim[] = [];
    let sourceFailed = false;
    for (const plugin of checkedPlugins) {
      try {
        const page = await input.operations.listPluginRegistryCatalog({
          sourceId: source.sourceId,
          page: 1,
          pageSize: 50,
          query: plugin.pluginId,
          signal: input.signal,
        });
        const exactItems = page.items.filter(
          (item) => item.pluginId === plugin.pluginId,
        );
        if (exactItems.length > 1) {
          sourceFailed = true;
          break;
        }
        const item = exactItems[0];
        if (item !== undefined) {
          sourceClaims.push({
            pluginId: plugin.pluginId,
            installedVersion: plugin.lifecycleVersion,
            advertisedVersion: item.currentVersion,
            relation: compareRegistryRelease(
              plugin.lifecycleVersion,
              item.currentVersion,
            ),
            item,
            source,
          });
        }
      } catch (error) {
        if (input.signal?.aborted === true) throw error;
        sourceFailed = true;
        break;
      }
    }
    if (sourceFailed) {
      sourceFailures.push({
        sourceId: source.sourceId,
        registryId: source.registryId,
        sourceDisplayName: source.displayName,
      });
    } else {
      claims.push(...sourceClaims);
    }
  }

  return {
    enabledSourceCount: sources.length,
    checkedSourceCount: sources.length - sourceFailures.length,
    installedPluginCount: installedPlugins.length,
    checkedPluginCount: checkedPlugins.length,
    uncheckedPluginCount: installedPlugins.length - checkedPlugins.length,
    acquisitionUnavailableReason: listing.acquisitionUnavailableReason,
    claims,
    sourceFailures,
  };
}

export function compareRegistryRelease(
  installedVersion: string,
  advertisedVersion: string,
): RegistryReleaseRelation {
  if (installedVersion === advertisedVersion) return "current";
  const installed = numericReleaseComponents(installedVersion);
  const advertised = numericReleaseComponents(advertisedVersion);
  if (installed === undefined || advertised === undefined) return "different";
  for (let index = 0; index < installed.length; index += 1) {
    const relation = compareUnsignedDecimal(
      installed[index] ?? "0",
      advertised[index] ?? "0",
    );
    if (relation < 0) return "higher";
    if (relation > 0) return "lower";
  }
  return "different";
}

function numericReleaseComponents(value: string): readonly string[] | undefined {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(value);
  return match === null ? undefined : match.slice(1);
}

function compareUnsignedDecimal(left: string, right: string): number {
  const normalizedLeft = left.replace(/^0+(?=\d)/, "");
  const normalizedRight = right.replace(/^0+(?=\d)/, "");
  if (normalizedLeft.length !== normalizedRight.length) {
    return normalizedLeft.length < normalizedRight.length ? -1 : 1;
  }
  return normalizedLeft < normalizedRight
    ? -1
    : normalizedLeft > normalizedRight
      ? 1
      : 0;
}

function compareRegistrySources(
  left: PluginRegistrySource,
  right: PluginRegistrySource,
): number {
  return (
    left.priority - right.priority || left.sourceId.localeCompare(right.sourceId)
  );
}
