import type { Disposable, MaybePromise } from "./contracts";

export class AsyncDisposalStack implements Disposable {
  readonly #entries: Array<() => MaybePromise<void>> = [];
  #disposed = false;

  use<T extends Disposable>(value: T): T {
    this.defer(() => value.dispose());
    return value;
  }

  defer(dispose: () => MaybePromise<void>): void {
    if (this.#disposed) {
      void Promise.resolve().then(dispose).catch(() => undefined);
      return;
    }
    this.#entries.push(dispose);
  }

  async dispose(): Promise<void> {
    if (this.#disposed) {
      return;
    }
    this.#disposed = true;
    const errors: unknown[] = [];
    for (let index = this.#entries.length - 1; index >= 0; index -= 1) {
      try {
        await this.#entries[index]();
      } catch (error) {
        errors.push(error);
      }
    }
    this.#entries.length = 0;
    if (errors.length === 1) {
      throw errors[0];
    }
    if (errors.length > 1) {
      throw new AggregateError(errors, "Multiple Shell disposal operations failed.");
    }
  }
}

export function asDisposable(
  value: Disposable | (() => MaybePromise<void>) | void,
): Disposable {
  if (value === undefined) {
    return { dispose() {} };
  }
  if (typeof value === "function") {
    return { dispose: value };
  }
  return value;
}

export class Signal<T> {
  readonly #listeners = new Set<(value: T) => void>();

  subscribe(listener: (value: T) => void): Disposable {
    this.#listeners.add(listener);
    return {
      dispose: () => {
        this.#listeners.delete(listener);
      },
    };
  }

  emit(value: T): void {
    for (const listener of [...this.#listeners]) {
      try {
        listener(value);
      } catch {
        // One presentation observer cannot prevent delivery to the others.
      }
    }
  }
}

export class DeadlineExceededError extends Error {
  constructor(label: string) {
    super(`${label} exceeded its deadline.`);
    this.name = "DeadlineExceededError";
  }
}

export async function withDeadline<T>(
  operation: Promise<T>,
  milliseconds: number,
  label: string,
): Promise<T> {
  let timeout: number | undefined;
  try {
    return await Promise.race([
      operation,
      new Promise<never>((_resolve, reject) => {
        timeout = window.setTimeout(
          () => reject(new DeadlineExceededError(label)),
          milliseconds,
        );
      }),
    ]);
  } finally {
    if (timeout !== undefined) {
      window.clearTimeout(timeout);
    }
  }
}
