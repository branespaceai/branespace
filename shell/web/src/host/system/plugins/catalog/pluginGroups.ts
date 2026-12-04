import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import { pluginCardStatus } from "../manager/pluginLifecyclePresentation";

interface PluginGroup {
  readonly id: "release" | "attention" | "rest" | "shared";
  readonly label: string;
  readonly note?: string;
  readonly plugins: readonly PluginLifecycleProjection[];
}

/** A group's cards within the bound; its heading still counts the whole group. */
interface VisiblePluginGroup extends PluginGroup {
  readonly total: number;
}

export const GROUP_ORDER: readonly PluginGroup["id"][] = ["release", "attention", "rest", "shared"];

/** Release changes and attention items lead; the rest follow; shared contract packages close the list. */
export function groupPlugins(
  plugins: readonly PluginLifecycleProjection[],
  inventory: PluginInventory | undefined,
): readonly PluginGroup[] {
  const groups = { release: [], attention: [], rest: [], shared: [] } as Record<PluginGroup["id"], PluginLifecycleProjection[]>;
  for (const plugin of plugins) {
    groups[plugin.sourceOnly ? "shared" : pluginCardStatus(plugin, inventory)?.group ?? "rest"].push(plugin);
  }
  return ([
    { id: "release", label: "Release changes", plugins: groups.release },
    { id: "attention", label: "Needs attention", plugins: groups.attention },
    { id: "rest", label: "Plugins", plugins: groups.rest },
    { id: "shared", label: "Shared contracts", note: "Definitions other plugins build on. There is nothing to install.", plugins: groups.shared },
  ] as const).filter((group) => group.plugins.length > 0);
}

/** "Other plugins" only when groups above them lead the list. */
export function groupLabel(group: PluginGroup, groups: readonly PluginGroup[]): string {
  return group.id === "rest" && groups.some((other) => other.id === "release" || other.id === "attention")
    ? "Other plugins" : group.label;
}

export function visiblePluginGroups(groups: readonly PluginGroup[], limit: number): readonly VisiblePluginGroup[] {
  let remaining = limit;
  return groups.map((group) => {
    const shown = group.plugins.slice(0, Math.max(0, remaining));
    remaining -= shown.length;
    return { ...group, total: group.plugins.length, plugins: shown };
  }).filter((group) => group.plugins.length > 0);
}
