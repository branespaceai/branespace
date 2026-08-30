import type {
  FrontendModuleDescriptor,
  FrontendModuleLoader,
  FrontendViewPlacement,
  ResolvedFrontendViewDescriptor,
} from "./contracts";

const IDENTITY = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const VERSION = /^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$/;

export interface BundledFrontendModule {
  readonly descriptor: FrontendModuleDescriptor;
  readonly load: FrontendModuleLoader;
}

export class FrontendModuleCatalog {
  readonly #entries = new Map<string, BundledFrontendModule>();

  constructor(entries: readonly BundledFrontendModule[]) {
    for (const entry of entries) {
      const descriptor = validateDescriptor(entry.descriptor);
      if (this.#entries.has(descriptor.id)) {
        throw new Error(`Duplicate frontend module identity ${descriptor.id}.`);
      }
      this.#entries.set(descriptor.id, {
        descriptor,
        load: entry.load,
      });
    }
  }

  listModules(): readonly FrontendModuleDescriptor[] {
    return [...this.#entries.values()].map((entry) =>
      structuredClone(entry.descriptor),
    );
  }

  listViews(
    placement: FrontendViewPlacement = "workspace",
  ): readonly ResolvedFrontendViewDescriptor[] {
    return [...this.#entries.values()]
      .flatMap((entry) =>
        entry.descriptor.views
          .filter(
            (view) => (view.placement ?? "workspace") === placement,
          )
          .map((view) => ({
            ...structuredClone(view),
            moduleId: entry.descriptor.id,
            moduleTitle: entry.descriptor.title,
          })),
      )
      .sort(
        (left, right) =>
          (left.category ?? "").localeCompare(right.category ?? "") ||
          left.title.localeCompare(right.title) ||
          left.moduleId.localeCompare(right.moduleId) ||
          left.id.localeCompare(right.id),
      );
  }

  findView(
    moduleId: string,
    contributionId: string,
  ): ResolvedFrontendViewDescriptor | undefined {
    const entry = this.#entries.get(moduleId);
    const view = entry?.descriptor.views.find(
      (candidate) => candidate.id === contributionId,
    );
    return view === undefined || entry === undefined
      ? undefined
      : {
          ...structuredClone(view),
          moduleId: entry.descriptor.id,
          moduleTitle: entry.descriptor.title,
        };
  }

  loader(moduleId: string): FrontendModuleLoader | undefined {
    return this.#entries.get(moduleId)?.load;
  }

  descriptor(moduleId: string): FrontendModuleDescriptor | undefined {
    const descriptor = this.#entries.get(moduleId)?.descriptor;
    return descriptor === undefined ? undefined : structuredClone(descriptor);
  }
}

function validateDescriptor(
  candidate: FrontendModuleDescriptor,
): FrontendModuleDescriptor {
  if (
    candidate.apiVersion !== 1 ||
    candidate.trust !== "bundled-trusted" ||
    !IDENTITY.test(candidate.id) ||
    candidate.title.trim().length === 0 ||
    !VERSION.test(candidate.version) ||
    !Array.isArray(candidate.backendPluginDependencies) ||
    !Array.isArray(candidate.views)
  ) {
    throw new TypeError("Bundled frontend module descriptor is invalid.");
  }
  const dependencyIds = new Set<string>();
  for (const pluginId of candidate.backendPluginDependencies) {
    if (!IDENTITY.test(pluginId) || dependencyIds.has(pluginId)) {
      throw new TypeError("Frontend module backend dependency is invalid.");
    }
    dependencyIds.add(pluginId);
  }
  const viewIds = new Set<string>();
  for (const view of candidate.views) {
    if (
      !IDENTITY.test(view.id) ||
      viewIds.has(view.id) ||
      view.title.trim().length === 0 ||
      view.description.trim().length === 0 ||
      !IDENTITY.test(view.hostId) ||
      (view.placement !== undefined &&
        view.placement !== "workspace" &&
        view.placement !== "system.module")
    ) {
      throw new TypeError("Bundled frontend view descriptor is invalid.");
    }
    viewIds.add(view.id);
  }
  return structuredClone(candidate);
}
