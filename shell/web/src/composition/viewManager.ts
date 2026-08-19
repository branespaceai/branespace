import type {
  Disposable,
  FrontendViewContext,
  FrontendViewController,
  FrontendViewInstance,
  FrontendViewSnapshot,
  MountedViewHost,
  ResolvedFrontendViewDescriptor,
} from "./contracts";
import type { ExtensionRegistry } from "./extensionRegistry";
import type { FrontendHostRegistry } from "./hostRegistry";
import { AsyncDisposalStack, Signal, withDeadline } from "./lifecycle";
import type { FrontendModuleRuntimeManager } from "./moduleRuntime";

const VIEW_CREATE_DEADLINE_MS = 5_000;
const VIEW_MOUNT_DEADLINE_MS = 5_000;
const VIEW_DISPOSAL_DEADLINE_MS = 2_000;

interface ViewRecord {
  readonly instance: FrontendViewInstance;
  readonly descriptor: ResolvedFrontendViewDescriptor;
  readonly abortController: AbortController;
  readonly lifecycle: AsyncDisposalStack;
  state: FrontendViewSnapshot["state"];
  active: boolean;
  disposed: boolean;
  container?: HTMLElement;
  controller?: FrontendViewController;
  mounted?: MountedViewHost;
  load?: Promise<void>;
  error?: string;
}

export class FrontendViewManager {
  readonly #views = new Map<string, ViewRecord>();
  readonly #changed = new Signal<readonly FrontendViewSnapshot[]>();
  #activeViewId: string | undefined;

  constructor(
    readonly modules: FrontendModuleRuntimeManager,
    readonly hosts: FrontendHostRegistry,
    readonly extensions: ExtensionRegistry,
  ) {}

  subscribe(
    listener: (snapshots: readonly FrontendViewSnapshot[]) => void,
  ): Disposable {
    return this.#changed.subscribe(listener);
  }

  snapshot(): readonly FrontendViewSnapshot[] {
    return [...this.#views.values()].map((record) => ({
      instance: structuredClone(record.instance),
      state: record.state,
      active: record.active,
      ...(record.error === undefined ? {} : { error: record.error }),
    }));
  }

  get activeViewId(): string | undefined {
    return this.#activeViewId;
  }

  createView(
    moduleId: string,
    contributionId: string,
    initialState: unknown = {},
  ): string {
    const descriptor = this.modules.catalog.findView(
      moduleId,
      contributionId,
    );
    if (descriptor === undefined) {
      throw new Error(
        `Frontend view ${moduleId}/${contributionId} is unavailable.`,
      );
    }
    const id = crypto.randomUUID();
    const instance: FrontendViewInstance = {
      id,
      moduleId,
      contributionId,
      hostId: descriptor.hostId,
      title: descriptor.title,
      state: structuredClone(initialState),
      createdAt: Date.now(),
    };
    this.#views.set(id, {
      instance,
      descriptor,
      abortController: new AbortController(),
      lifecycle: new AsyncDisposalStack(),
      state: "created",
      active: false,
      disposed: false,
    });
    this.activateView(id);
    this.emit();
    return id;
  }

  attachView(viewId: string, container: HTMLElement): void {
    const record = this.#views.get(viewId);
    if (record === undefined || record.disposed) {
      return;
    }
    if (record.container !== undefined) {
      if (record.container !== container) {
        throw new Error(`Frontend view ${viewId} is already attached.`);
      }
      return;
    }
    record.container = container;
    record.state = "loading";
    this.emit();
    record.load = this.loadView(record);
    void record.load;
  }

  activateView(viewId: string): void {
    const next = this.#views.get(viewId);
    if (next === undefined || next.disposed || next.state === "closing") {
      return;
    }
    const previous =
      this.#activeViewId === undefined
        ? undefined
        : this.#views.get(this.#activeViewId);
    if (previous === next) {
      return;
    }
    if (previous !== undefined) {
      previous.active = false;
      void Promise.resolve(previous.mounted?.deactivate()).catch(() => undefined);
    }
    next.active = true;
    this.#activeViewId = viewId;
    void Promise.resolve(next.mounted?.activate()).catch(() => undefined);
    this.emit();
  }

  async closeView(viewId: string): Promise<void> {
    const record = this.#views.get(viewId);
    if (record === undefined || record.disposed) {
      return;
    }
    record.disposed = true;
    record.state = "closing";
    record.abortController.abort();
    this.emit();

    const wasActive = this.#activeViewId === viewId;
    const errors: unknown[] = [];
    if (record.mounted !== undefined) {
      try {
        await disposeWithinDeadline(
          record.mounted,
          `Frontend view ${viewId} host disposal`,
        );
      } catch (error) {
        errors.push(error);
      }
      record.mounted = undefined;
      record.controller = undefined;
    } else if (record.controller !== undefined) {
      try {
        await disposeWithinDeadline(
          record.controller,
          `Frontend view ${viewId} controller disposal`,
        );
      } catch (error) {
        errors.push(error);
      }
      record.controller = undefined;
    }
    try {
      await withDeadline(
        record.lifecycle.dispose(),
        VIEW_DISPOSAL_DEADLINE_MS,
        `Frontend view ${viewId} registration disposal`,
      );
    } catch (error) {
      errors.push(error);
    }
    this.#views.delete(viewId);

    if (wasActive) {
      this.#activeViewId = undefined;
      const next = [...this.#views.values()].at(-1);
      if (next !== undefined) {
        this.activateView(next.instance.id);
      }
    }
    this.emit();
    if (errors.length === 1) {
      throw errors[0];
    }
    if (errors.length > 1) {
      throw new AggregateError(errors, "Frontend view disposal failed.");
    }
  }

  async closeAll(): Promise<void> {
    const errors: unknown[] = [];
    for (const viewId of [...this.#views.keys()].reverse()) {
      try {
        await this.closeView(viewId);
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length > 0) {
      throw new AggregateError(errors, "Frontend view shutdown failed.");
    }
  }

  private async loadView(record: ViewRecord): Promise<void> {
    const context: FrontendViewContext = {
      view: record.instance,
      abortSignal: record.abortController.signal,
      extensions: {
        createOutlet: (descriptor) =>
          record.lifecycle.use(
            this.extensions
              .outletApi(record.instance.id)
              .createOutlet(descriptor),
          ),
      },
      setTitle: (title) => {
        if (record.disposed || title.trim().length === 0) {
          return;
        }
        record.instance.title = title;
        this.emit();
      },
    };

    let controllerPromise: Promise<FrontendViewController> | undefined;
    let mountPromise: Promise<MountedViewHost> | undefined;
    try {
      controllerPromise = this.modules.createView(
        record.instance.moduleId,
        record.instance.contributionId,
        context,
      );
      const controller = await withDeadline(
        controllerPromise,
        VIEW_CREATE_DEADLINE_MS,
        `Frontend view ${record.instance.id} creation`,
      );
      if (record.disposed) {
        await disposeWithinDeadline(
          controller,
          `Frontend view ${record.instance.id} late-controller disposal`,
        );
        return;
      }
      record.controller = controller;
      const host = this.hosts.resolve(record.instance.hostId);
      if (host === undefined) {
        throw new Error("Required frontend presentation host is unavailable.");
      }
      const container = record.container;
      if (container === undefined) {
        throw new Error("Frontend view mount target is unavailable.");
      }
      record.controller = undefined;
      mountPromise = host.mount({ container, controller, context });
      const mounted = await withDeadline(
        mountPromise,
        VIEW_MOUNT_DEADLINE_MS,
        `Frontend view ${record.instance.id} mount`,
      );
      mountPromise = undefined;
      if (record.disposed) {
        await disposeWithinDeadline(
          mounted,
          `Frontend view ${record.instance.id} late-mount disposal`,
        );
        return;
      }
      record.mounted = mounted;
      record.state = "mounted";
      if (record.active) {
        await mounted.activate();
      } else {
        await mounted.deactivate();
      }
      this.emit();
    } catch {
      if (mountPromise !== undefined) {
        void mountPromise
          .then((mounted) =>
            disposeWithinDeadline(
              mounted,
              `Frontend view ${record.instance.id} timed-out mount disposal`,
            ),
          )
          .catch(() => undefined);
      } else if (
        record.controller === undefined &&
        controllerPromise !== undefined
      ) {
        void controllerPromise
          .then((controller) =>
            disposeWithinDeadline(
              controller,
              `Frontend view ${record.instance.id} timed-out controller disposal`,
            ),
          )
          .catch(() => undefined);
      }
      if (record.controller !== undefined) {
        await disposeWithinDeadline(
          record.controller,
          `Frontend view ${record.instance.id} failed-controller disposal`,
        ).catch(() => undefined);
        record.controller = undefined;
      }
      if (record.disposed) {
        return;
      }
      record.state = "failed";
      record.error = "Frontend view unavailable.";
      await record.lifecycle.dispose().catch(() => undefined);
      this.emit();
    }
  }

  private emit(): void {
    this.#changed.emit(this.snapshot());
  }
}

async function disposeWithinDeadline(
  disposable: Disposable,
  label: string,
): Promise<void> {
  await withDeadline(
    Promise.resolve(disposable.dispose()),
    VIEW_DISPOSAL_DEADLINE_MS,
    label,
  );
}
