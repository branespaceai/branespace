import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleContext,
  FrontendModuleRuntime,
  FrontendModuleSnapshot,
  FrontendViewContext,
  FrontendViewController,
} from "./contracts";
import type { FrontendModuleCatalog } from "./catalog";
import type { ExtensionRegistry } from "./extensionRegistry";
import type { LocalUiCommandRegistry } from "./localUiCommandRegistry";
import {
  AsyncDisposalStack,
  DeadlineExceededError,
  Signal,
  withDeadline,
} from "./lifecycle";
import type { PresentationRegistry } from "./presentationRegistry";

const MODULE_LOAD_DEADLINE_MS = 5_000;
const MODULE_ACTIVATION_DEADLINE_MS = 5_000;
const MODULE_DISPOSAL_DEADLINE_MS = 2_000;

interface LoadedModuleRecord {
  readonly moduleId: string;
  readonly runtime: FrontendModuleRuntime;
  readonly abortController: AbortController;
  readonly lifecycle: AsyncDisposalStack;
}

export class FrontendModuleRuntimeManager {
  readonly #records = new Map<string, LoadedModuleRecord>();
  readonly #loads = new Map<string, Promise<FrontendModuleRuntime>>();
  readonly #loadControllers = new Map<string, AbortController>();
  readonly #statuses = new Map<string, FrontendModuleSnapshot>();
  readonly #changed = new Signal<readonly FrontendModuleSnapshot[]>();
  #safeMode = false;

  constructor(
    readonly catalog: FrontendModuleCatalog,
    readonly extensions: ExtensionRegistry,
    readonly presentations: PresentationRegistry,
    readonly uiCommands: LocalUiCommandRegistry,
  ) {
    for (const descriptor of catalog.listModules()) {
      this.#statuses.set(descriptor.id, {
        moduleId: descriptor.id,
        state: "unloaded",
      });
    }
  }

  subscribe(
    listener: (snapshots: readonly FrontendModuleSnapshot[]) => void,
  ): Disposable {
    return this.#changed.subscribe(listener);
  }

  snapshot(): readonly FrontendModuleSnapshot[] {
    return this.catalog.listModules().map(
      (descriptor) =>
        this.#statuses.get(descriptor.id) ?? {
          moduleId: descriptor.id,
          state: "unloaded",
        },
    );
  }

  get safeMode(): boolean {
    return this.#safeMode;
  }

  async createView(
    moduleId: string,
    contributionId: string,
    context: FrontendViewContext,
  ): Promise<FrontendViewController> {
    const runtime = await this.load(moduleId);
    const controller = await runtime.createView(contributionId, context);
    if (
      controller === null ||
      typeof controller !== "object" ||
      controller.kind !== "dom" ||
      typeof controller.mount !== "function" ||
      typeof controller.dispose !== "function"
    ) {
      throw new TypeError("Frontend module returned an invalid view controller.");
    }
    return controller;
  }

  async load(moduleId: string): Promise<FrontendModuleRuntime> {
    const existing = this.#records.get(moduleId);
    if (existing !== undefined) {
      return existing.runtime;
    }
    if (this.#safeMode) {
      throw new Error("Frontend safe mode blocks feature module loading.");
    }
    const pending = this.#loads.get(moduleId);
    if (pending !== undefined) {
      return pending;
    }
    const abortController = new AbortController();
    const load = this.loadInternal(moduleId, abortController);
    this.#loads.set(moduleId, load);
    this.#loadControllers.set(moduleId, abortController);
    try {
      return await load;
    } finally {
      if (this.#loads.get(moduleId) === load) {
        this.#loads.delete(moduleId);
      }
      if (this.#loadControllers.get(moduleId) === abortController) {
        this.#loadControllers.delete(moduleId);
      }
    }
  }

  async enterSafeMode(): Promise<void> {
    this.#safeMode = true;
    await this.disposeAll();
  }

  leaveSafeMode(): void {
    this.#safeMode = false;
  }

  async disposeModule(moduleId: string): Promise<void> {
    const record = this.#records.get(moduleId);
    if (record === undefined) {
      const pending = this.#loads.get(moduleId);
      if (pending !== undefined) {
        this.setStatus({ moduleId, state: "disposing" });
        this.#loadControllers.get(moduleId)?.abort();
        await withDeadline(
          pending.then(
            () => undefined,
            () => undefined,
          ),
          MODULE_DISPOSAL_DEADLINE_MS,
          `Frontend module ${moduleId} pending-load disposal`,
        ).catch(() => undefined);
      }
      this.setStatus({ moduleId, state: "unloaded" });
      return;
    }
    this.#records.delete(moduleId);
    this.setStatus({ moduleId, state: "disposing" });
    record.abortController.abort();
    const errors: unknown[] = [];
    try {
      await withDeadline(
        Promise.resolve(record.runtime.dispose()),
        MODULE_DISPOSAL_DEADLINE_MS,
        `Frontend module ${moduleId} runtime disposal`,
      );
    } catch (error) {
      errors.push(error);
    }
    try {
      await withDeadline(
        record.lifecycle.dispose(),
        MODULE_DISPOSAL_DEADLINE_MS,
        `Frontend module ${moduleId} registration disposal`,
      );
    } catch (error) {
      errors.push(error);
    }
    this.setStatus({ moduleId, state: "unloaded" });
    if (errors.length === 1) {
      throw errors[0];
    }
    if (errors.length > 1) {
      throw new AggregateError(errors, "Frontend module disposal failed.");
    }
  }

  async disposeAll(): Promise<void> {
    const errors: unknown[] = [];
    const moduleIds = [
      ...new Set([...this.#records.keys(), ...this.#loads.keys()]),
    ].reverse();
    for (const moduleId of moduleIds) {
      try {
        await this.disposeModule(moduleId);
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length > 0) {
      throw new AggregateError(errors, "Frontend module shutdown failed.");
    }
  }

  private async loadInternal(
    moduleId: string,
    abortController: AbortController,
  ): Promise<FrontendModuleRuntime> {
    const descriptor = this.catalog.descriptor(moduleId);
    const loader = this.catalog.loader(moduleId);
    if (descriptor === undefined || loader === undefined) {
      throw new Error(`Bundled frontend module ${moduleId} is unavailable.`);
    }
    if (descriptor.trust !== "bundled-trusted") {
      throw new Error("Only bundled trusted modules may enter the Shell realm.");
    }
    this.setStatus({ moduleId, state: "loading" });
    const lifecycle = new AsyncDisposalStack();
    let activation: Promise<FrontendModuleRuntime> | undefined;
    try {
      const module = await withDeadline(
        loader(),
        MODULE_LOAD_DEADLINE_MS,
        `Frontend module ${moduleId} load`,
      );
      if (abortController.signal.aborted) {
        throw new Error("Frontend module loading was cancelled.");
      }
      validateModule(module);
      const context: FrontendModuleContext = {
        moduleId,
        abortSignal: abortController.signal,
        extensions: {
          contribute: (contribution) =>
            lifecycle.use(
              this.extensions
                .contributionApi(moduleId)
                .contribute(contribution),
            ),
        },
        presentations: {
          register: (contribution) =>
            lifecycle.use(
              this.presentations
                .contributionApi(moduleId)
                .register(contribution),
            ),
          decorate: (contribution) =>
            lifecycle.use(
              this.presentations
                .contributionApi(moduleId)
                .decorate(contribution),
            ),
        },
        uiCommands: {
          register: (command) =>
            lifecycle.use(
              this.uiCommands.registrationApi(moduleId).register(command),
            ),
        },
      };
      activation = Promise.resolve(module.activate(context));
      const runtime = await withDeadline(
        activation,
        MODULE_ACTIVATION_DEADLINE_MS,
        `Frontend module ${moduleId} activation`,
      );
      validateRuntime(runtime);
      if (abortController.signal.aborted || this.#safeMode) {
        await runtime.dispose();
        throw new Error("Frontend module activation was cancelled.");
      }
      this.#records.set(moduleId, {
        moduleId,
        runtime,
        abortController,
        lifecycle,
      });
      this.setStatus({ moduleId, state: "loaded" });
      return runtime;
    } catch (error) {
      abortController.abort();
      if (activation !== undefined && error instanceof DeadlineExceededError) {
        void activation
          .then((runtime) => runtime.dispose())
          .catch(() => undefined);
      }
      await lifecycle.dispose().catch(() => undefined);
      this.setStatus(
        abortController.signal.aborted
          ? { moduleId, state: "unloaded" }
          : {
              moduleId,
              state: "failed",
              error: boundedError(error),
            },
      );
      throw error;
    }
  }

  private setStatus(snapshot: FrontendModuleSnapshot): void {
    this.#statuses.set(snapshot.moduleId, snapshot);
    this.#changed.emit(this.snapshot());
  }
}

function validateModule(
  module: FrontendContributionModule,
): asserts module is FrontendContributionModule {
  if (
    module === null ||
    typeof module !== "object" ||
    module.apiVersion !== 1 ||
    typeof module.activate !== "function"
  ) {
    throw new TypeError("Bundled frontend module API is invalid.");
  }
}

function validateRuntime(
  runtime: FrontendModuleRuntime,
): asserts runtime is FrontendModuleRuntime {
  if (
    runtime === null ||
    typeof runtime !== "object" ||
    typeof runtime.createView !== "function" ||
    typeof runtime.dispose !== "function"
  ) {
    throw new TypeError("Bundled frontend module runtime is invalid.");
  }
}

function boundedError(error: unknown): string {
  if (error instanceof DeadlineExceededError) {
    return error.message;
  }
  return "Bundled frontend module unavailable.";
}
