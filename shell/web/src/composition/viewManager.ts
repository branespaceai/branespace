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

interface ViewAttachment {
  readonly abortController: AbortController;
  readonly lifecycle: AsyncDisposalStack;
  readonly container: HTMLElement;
  disposed: boolean;
  controller?: FrontendViewController;
  mounted?: MountedViewHost;
  load?: Promise<void>;
}

interface ViewRecord {
  readonly instance: FrontendViewInstance;
  readonly descriptor: ResolvedFrontendViewDescriptor;
  release: Promise<void>;
  state: FrontendViewSnapshot["state"];
  active: boolean;
  disposed: boolean;
  attachment?: ViewAttachment;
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

  setViewTitle(viewId: string, title: string): void {
    const record = this.#views.get(viewId);
    const exactTitle = title.trim();
    if (
      record === undefined ||
      record.disposed ||
      record.state === "closing" ||
      exactTitle.length === 0
    ) {
      return;
    }
    record.instance.title = exactTitle;
    this.emit();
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
      release: Promise.resolve(),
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
    if (record.attachment !== undefined) {
      if (record.attachment.container !== container) {
        throw new Error(`Frontend view ${viewId} is already attached.`);
      }
      return;
    }
    const attachment: ViewAttachment = {
      abortController: new AbortController(),
      lifecycle: new AsyncDisposalStack(),
      container,
      disposed: false,
    };
    record.attachment = attachment;
    record.state = "loading";
    record.error = undefined;
    this.emit();
    attachment.load = this.loadView(record, attachment, record.release);
    void attachment.load;
  }

  async detachView(viewId: string, container: HTMLElement): Promise<void> {
    const record = this.#views.get(viewId);
    const attachment = record?.attachment;
    if (
      record === undefined ||
      record.disposed ||
      attachment === undefined ||
      attachment.container !== container
    ) {
      return;
    }
    record.attachment = undefined;
    attachment.disposed = true;
    attachment.abortController.abort();
    record.state = "created";
    record.error = undefined;
    this.emit();
    record.release = appendDisposal(
      record.release,
      () =>
        disposeAttachment(
          attachment,
          `Frontend view ${viewId} detached attachment`,
        ),
    );
    await record.release;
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
      void Promise.resolve(previous.attachment?.mounted?.deactivate()).catch(
        () => undefined,
      );
    }
    next.active = true;
    this.#activeViewId = viewId;
    void Promise.resolve(next.attachment?.mounted?.activate()).catch(
      () => undefined,
    );
    this.emit();
  }

  async closeView(viewId: string): Promise<void> {
    const record = this.#views.get(viewId);
    if (record === undefined || record.disposed) {
      return;
    }
    record.disposed = true;
    record.state = "closing";
    const attachment = record.attachment;
    record.attachment = undefined;
    if (attachment !== undefined) {
      attachment.disposed = true;
      attachment.abortController.abort();
    }
    const wasActive = this.#activeViewId === viewId;
    this.#views.delete(viewId);
    if (wasActive) {
      this.#activeViewId = undefined;
      const next = [...this.#views.values()].at(-1);
      if (next !== undefined) {
        this.activateView(next.instance.id);
      }
    }
    // The browser view is a disposable projection. Remove it from the visible
    // workspace immediately, then finish bounded module cleanup without making
    // the user wait for an aborted stream or late mount to settle.
    this.emit();

    const errors: unknown[] = [];
    if (attachment !== undefined) {
      record.release = appendDisposal(
        record.release,
        () =>
          disposeAttachment(
            attachment,
            `Frontend view ${viewId} attachment disposal`,
          ),
      );
      try {
        await record.release;
      } catch (error) {
        errors.push(error);
      }
    } else {
      try {
        await record.release;
      } catch (error) {
        errors.push(error);
      }
    }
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

  private async loadView(
    record: ViewRecord,
    attachment: ViewAttachment,
    priorRelease: Promise<void>,
  ): Promise<void> {
    const context: FrontendViewContext = {
      view: record.instance,
      abortSignal: attachment.abortController.signal,
      extensions: {
        createOutlet: (descriptor) =>
          attachment.lifecycle.use(
            this.extensions
              .outletApi(record.instance.id)
              .createOutlet(descriptor),
          ),
      },
      setTitle: (title) => {
        if (
          !isCurrentAttachment(record, attachment) ||
          title.trim().length === 0
        ) {
          return;
        }
        record.instance.title = title;
        this.emit();
      },
    };

    let controllerPromise: Promise<FrontendViewController> | undefined;
    let mountPromise: Promise<MountedViewHost> | undefined;
    try {
      await priorRelease;
      if (!isCurrentAttachment(record, attachment)) {
        return;
      }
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
      if (!isCurrentAttachment(record, attachment)) {
        await disposeWithinDeadline(
          controller,
          `Frontend view ${record.instance.id} late-controller disposal`,
        );
        return;
      }
      attachment.controller = controller;
      const host = this.hosts.resolve(record.instance.hostId);
      if (host === undefined) {
        throw new Error("Required frontend presentation host is unavailable.");
      }
      attachment.controller = undefined;
      mountPromise = host.mount({
        container: attachment.container,
        controller,
        context,
      });
      const mounted = await withDeadline(
        mountPromise,
        VIEW_MOUNT_DEADLINE_MS,
        `Frontend view ${record.instance.id} mount`,
      );
      mountPromise = undefined;
      if (!isCurrentAttachment(record, attachment)) {
        await disposeWithinDeadline(
          mounted,
          `Frontend view ${record.instance.id} late-mount disposal`,
        );
        return;
      }
      attachment.mounted = mounted;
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
        attachment.controller === undefined &&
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
      if (attachment.controller !== undefined) {
        await disposeWithinDeadline(
          attachment.controller,
          `Frontend view ${record.instance.id} failed-controller disposal`,
        ).catch(() => undefined);
        attachment.controller = undefined;
      }
      if (!isCurrentAttachment(record, attachment)) {
        return;
      }
      record.state = "failed";
      record.error = "Frontend view unavailable.";
      await attachment.lifecycle.dispose().catch(() => undefined);
      this.emit();
    }
  }

  private emit(): void {
    this.#changed.emit(this.snapshot());
  }
}

function isCurrentAttachment(
  record: ViewRecord,
  attachment: ViewAttachment,
): boolean {
  return (
    !record.disposed &&
    !attachment.disposed &&
    record.attachment === attachment
  );
}

function appendDisposal(
  previous: Promise<void>,
  dispose: () => Promise<void>,
): Promise<void> {
  return previous.then(dispose, async (previousError) => {
    try {
      await dispose();
    } catch (disposalError) {
      throw new AggregateError(
        [previousError, disposalError],
        "Frontend view attachment disposal failed.",
      );
    }
    throw previousError;
  });
}

async function disposeAttachment(
  attachment: ViewAttachment,
  label: string,
): Promise<void> {
  const errors: unknown[] = [];
  if (attachment.mounted !== undefined) {
    const mounted = attachment.mounted;
    attachment.mounted = undefined;
    attachment.controller = undefined;
    try {
      await disposeWithinDeadline(mounted, `${label} host`);
    } catch (error) {
      errors.push(error);
    }
  } else if (attachment.controller !== undefined) {
    const controller = attachment.controller;
    attachment.controller = undefined;
    try {
      await disposeWithinDeadline(controller, `${label} controller`);
    } catch (error) {
      errors.push(error);
    }
  }
  try {
    await withDeadline(
      attachment.lifecycle.dispose(),
      VIEW_DISPOSAL_DEADLINE_MS,
      `${label} registration`,
    );
  } catch (error) {
    errors.push(error);
  }
  if (errors.length === 1) {
    throw errors[0];
  }
  if (errors.length > 1) {
    throw new AggregateError(errors, `${label} failed.`);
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
