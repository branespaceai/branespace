import type {
  Disposable,
  ExtensionContribution,
  ExtensionContributionApi,
  ExtensionOutletApi,
  ExtensionOutletDescriptor,
} from "./contracts";
import { asDisposable, Signal } from "./lifecycle";

interface ContributionRecord {
  readonly key: string;
  readonly moduleId: string;
  readonly contribution: ExtensionContribution<unknown>;
}

interface OutletRecord {
  readonly key: string;
  readonly viewId: string;
  readonly descriptor: ExtensionOutletDescriptor<unknown>;
}

interface MountRecord {
  readonly key: string;
  readonly contributionKey: string;
  readonly outletKey: string;
  readonly abortController: AbortController;
  closed: boolean;
  disposable?: Disposable;
}

export interface ExtensionRegistrySnapshot {
  readonly contributions: readonly {
    moduleId: string;
    contributionId: string;
    target: string;
  }[];
  readonly outlets: readonly {
    viewId: string;
    instanceId: string;
    target: string;
  }[];
  readonly mountCount: number;
}

export class ExtensionRegistry {
  readonly #contributions = new Map<string, ContributionRecord>();
  readonly #outlets = new Map<string, OutletRecord>();
  readonly #mounts = new Map<string, MountRecord>();
  readonly #changed = new Signal<ExtensionRegistrySnapshot>();

  contributionApi(moduleId: string): ExtensionContributionApi {
    return {
      contribute: <TSnapshot>(
        contribution: ExtensionContribution<TSnapshot>,
      ) =>
        this.registerContribution(
          moduleId,
          contribution as ExtensionContribution<unknown>,
        ),
    };
  }

  outletApi(viewId: string): ExtensionOutletApi {
    return {
      createOutlet: <TSnapshot>(
        descriptor: ExtensionOutletDescriptor<TSnapshot>,
      ) =>
        this.registerOutlet(
          viewId,
          descriptor as ExtensionOutletDescriptor<unknown>,
        ),
    };
  }

  subscribe(listener: (snapshot: ExtensionRegistrySnapshot) => void): Disposable {
    return this.#changed.subscribe(listener);
  }

  snapshot(): ExtensionRegistrySnapshot {
    return {
      contributions: [...this.#contributions.values()]
        .map((record) => ({
          moduleId: record.moduleId,
          contributionId: record.contribution.id,
          target: record.contribution.target,
        }))
        .sort(
          (left, right) =>
            left.target.localeCompare(right.target) ||
            left.moduleId.localeCompare(right.moduleId) ||
            left.contributionId.localeCompare(right.contributionId),
        ),
      outlets: [...this.#outlets.values()]
        .map((record) => ({
          viewId: record.viewId,
          instanceId: record.descriptor.instanceId,
          target: record.descriptor.target,
        }))
        .sort(
          (left, right) =>
            left.target.localeCompare(right.target) ||
            left.viewId.localeCompare(right.viewId) ||
            left.instanceId.localeCompare(right.instanceId),
        ),
      mountCount: this.#mounts.size,
    };
  }

  private registerContribution(
    moduleId: string,
    contribution: ExtensionContribution<unknown>,
  ): Disposable {
    const key = `${moduleId}\0${contribution.id}`;
    if (this.#contributions.has(key)) {
      throw new Error(
        `Duplicate extension contribution ${moduleId}/${contribution.id}.`,
      );
    }
    const record = { key, moduleId, contribution };
    this.#contributions.set(key, record);
    this.reconcileTarget(contribution.target);
    this.emit();
    return {
      dispose: () => {
        if (this.#contributions.get(key) !== record) {
          return;
        }
        this.#contributions.delete(key);
        this.reconcileTarget(contribution.target);
        this.emit();
      },
    };
  }

  private registerOutlet(
    viewId: string,
    descriptor: ExtensionOutletDescriptor<unknown>,
  ): Disposable {
    const key = `${viewId}\0${descriptor.instanceId}`;
    if (this.#outlets.has(key)) {
      throw new Error(
        `Duplicate extension outlet ${viewId}/${descriptor.instanceId}.`,
      );
    }
    const record = { key, viewId, descriptor };
    this.#outlets.set(key, record);
    this.reconcileOutlet(record);
    this.emit();
    return {
      dispose: () => {
        if (this.#outlets.get(key) !== record) {
          return;
        }
        this.#outlets.delete(key);
        for (const mount of [...this.#mounts.values()]) {
          if (mount.outletKey === key) {
            this.disposeMount(mount);
          }
        }
        this.emit();
      },
    };
  }

  private reconcileTarget(target: string): void {
    for (const outlet of this.#outlets.values()) {
      if (outlet.descriptor.target === target) {
        this.reconcileOutlet(outlet);
      }
    }
  }

  private reconcileOutlet(outlet: OutletRecord): void {
    const candidates = [...this.#contributions.values()]
      .filter(
        (record) => record.contribution.target === outlet.descriptor.target,
      )
      .sort(
        (left, right) =>
          (right.contribution.priority ?? 0) -
            (left.contribution.priority ?? 0) ||
          left.moduleId.localeCompare(right.moduleId) ||
          left.contribution.id.localeCompare(right.contribution.id),
      );
    const desired = new Set(
      (outlet.descriptor.cardinality === "one"
        ? candidates.slice(0, 1)
        : candidates
      ).map((record) => record.key),
    );

    for (const mount of [...this.#mounts.values()]) {
      if (
        mount.outletKey === outlet.key &&
        !desired.has(mount.contributionKey)
      ) {
        this.disposeMount(mount);
      }
    }
    for (const contribution of candidates) {
      if (!desired.has(contribution.key)) {
        continue;
      }
      const mountKey = `${contribution.key}\0${outlet.key}`;
      if (!this.#mounts.has(mountKey)) {
        this.mountContribution(mountKey, contribution, outlet);
      }
    }
  }

  private mountContribution(
    key: string,
    contribution: ContributionRecord,
    outlet: OutletRecord,
  ): void {
    const abortController = new AbortController();
    const mount: MountRecord = {
      key,
      contributionKey: contribution.key,
      outletKey: outlet.key,
      abortController,
      closed: false,
    };
    this.#mounts.set(key, mount);
    void Promise.resolve(
      contribution.contribution.mount(outlet.descriptor.container, {
        moduleId: contribution.moduleId,
        viewId: outlet.viewId,
        outletInstanceId: outlet.descriptor.instanceId,
        abortSignal: abortController.signal,
        getSnapshot: outlet.descriptor.getSnapshot,
      }),
    )
      .then(async (value) => {
        const disposable = asDisposable(value);
        if (mount.closed || this.#mounts.get(key) !== mount) {
          await disposable.dispose();
          return;
        }
        mount.disposable = disposable;
      })
      .catch(() => {
        if (this.#mounts.get(key) === mount) {
          this.#mounts.delete(key);
          mount.closed = true;
          this.emit();
        }
      });
  }

  private disposeMount(mount: MountRecord): void {
    if (mount.closed) {
      return;
    }
    mount.closed = true;
    mount.abortController.abort();
    this.#mounts.delete(mount.key);
    void Promise.resolve(mount.disposable?.dispose()).catch(() => undefined);
  }

  private emit(): void {
    this.#changed.emit(this.snapshot());
  }
}
