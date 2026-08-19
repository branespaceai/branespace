import type {
  Disposable,
  FrontendViewHost,
  MountedViewHost,
} from "./contracts";
import { asDisposable } from "./lifecycle";

interface HostRecord {
  readonly ownerModuleId: string;
  readonly host: FrontendViewHost;
}

export class FrontendHostRegistry {
  readonly #hosts = new Map<string, HostRecord>();

  register(
    ownerModuleId: string,
    host: FrontendViewHost,
  ): Disposable {
    if (this.#hosts.has(host.id)) {
      throw new Error(`Frontend host ${host.id} already has an owner.`);
    }
    this.#hosts.set(host.id, { ownerModuleId, host });
    return {
      dispose: () => {
        const current = this.#hosts.get(host.id);
        if (current?.host === host && current.ownerModuleId === ownerModuleId) {
          this.#hosts.delete(host.id);
        }
      },
    };
  }

  resolve(hostId: string): FrontendViewHost | undefined {
    return this.#hosts.get(hostId)?.host;
  }

  list(): readonly { hostId: string; ownerModuleId: string }[] {
    return [...this.#hosts.entries()]
      .map(([hostId, record]) => ({
        hostId,
        ownerModuleId: record.ownerModuleId,
      }))
      .sort((left, right) => left.hostId.localeCompare(right.hostId));
  }
}

export const NATIVE_DOM_HOST_ID = "ai.branespace.shell.native";

export const nativeDomHost: FrontendViewHost = {
  id: NATIVE_DOM_HOST_ID,
  async mount(request): Promise<MountedViewHost> {
    let mountDisposable: Disposable | undefined;
    try {
      mountDisposable = asDisposable(
        await request.controller.mount(request.container, request.context),
      );
    } catch (error) {
      await request.controller.dispose();
      throw error;
    }
    return {
      async activate() {
        await request.controller.activate?.();
      },
      async deactivate() {
        await request.controller.deactivate?.();
      },
      async dispose() {
        const errors: unknown[] = [];
        try {
          await mountDisposable?.dispose();
        } catch (error) {
          errors.push(error);
        }
        try {
          await request.controller.dispose();
        } catch (error) {
          errors.push(error);
        }
        if (errors.length === 1) {
          throw errors[0];
        }
        if (errors.length > 1) {
          throw new AggregateError(errors, "Native frontend view disposal failed.");
        }
      },
    };
  },
};
