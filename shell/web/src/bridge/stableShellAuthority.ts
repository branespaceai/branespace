import type {
  AgenticViewAttribution,
  AgenticViewOperations,
} from "../contracts/agentic";
import type {
  TrustedCommandOperations,
  TrustedShellSession,
} from "./trustedShellSession";
import {
  ShellAuthorityRecoveryError,
  type ShellAuthorityRecovery,
} from "./browserBindingRecovery";

export type ShellAuthorityState =
  | "active"
  | "reconnecting"
  | "unpaired"
  | "security_failure"
  | "disposed";

export interface ShellAuthoritySnapshot {
  readonly generation: number;
  readonly state: ShellAuthorityState;
}

export interface StableShellAuthorityController {
  readonly commands: TrustedCommandOperations;
  snapshot(): ShellAuthoritySnapshot;
  subscribe(listener: (snapshot: ShellAuthoritySnapshot) => void): () => void;
  installSession(session: TrustedShellSession): void;
  suspend(reason: "unpaired" | "security_failure"): void;
  dispose(): void;
}

interface ActiveGeneration {
  readonly generation: number;
  readonly session: TrustedShellSession;
  unsubscribeInvalidation: () => void;
}

const RECOVERY_RETRY_DELAYS_MS = [250, 1_000, 2_500, 5_000] as const;

interface ResolvedOperations<T extends object> {
  readonly generation: number;
  readonly operations: T;
}

type OperationRecord = Record<string, unknown>;
interface OperationShape {
  readonly [key: string]: true | OperationShape;
}

export class ShellAuthorityUnavailableError extends Error {
  constructor(readonly authorityState: Exclude<ShellAuthorityState, "active">) {
    super(`Command authority unavailable (${authorityState}).`);
    this.name = "ShellAuthorityUnavailableError";
  }
}

/**
 * Keeps presentation-facing operation identities independent of ephemeral
 * bearer/presenter generations. Every invocation resolves the current
 * generation at call time; no raw credential or generic transport escapes.
 */
export function createStableShellAuthorityController(
  initialSession: TrustedShellSession,
  recovery?: ShellAuthorityRecovery,
): StableShellAuthorityController {
  if (!initialSession.isActive()) {
    throw new ShellAuthorityUnavailableError("reconnecting");
  }

  let state: ShellAuthorityState = "active";
  let generation = 1;
  let active: ActiveGeneration | undefined;
  let recoveryEpoch = 0;
  let recoveryTimer: number | undefined;
  const listeners = new Set<(snapshot: ShellAuthoritySnapshot) => void>();
  const commandShape = captureOperationShape(initialSession.commands, "commands");

  function authoritySnapshot(): ShellAuthoritySnapshot {
    return Object.freeze({ generation, state });
  }

  function publish(): void {
    const next = authoritySnapshot();
    for (const listener of [...listeners]) {
      try {
        listener(next);
      } catch {
        // One disposable UI observer cannot retain authority or prevent the
        // remaining observers from seeing a generation transition.
      }
    }
  }

  function currentCommands(): ResolvedOperations<TrustedCommandOperations> {
    const current = active;
    if (
      state !== "active" ||
      current === undefined ||
      !current.session.isActive() ||
      state !== "active" ||
      active !== current
    ) {
      throw new ShellAuthorityUnavailableError(
        state === "active" ? "reconnecting" : state,
      );
    }
    return {
      generation: current.generation,
      operations: current.session.commands,
    };
  }

  function observeInvalidation(
    installedGeneration: number,
    session: TrustedShellSession,
  ): void {
    const current = active;
    if (
      current?.generation !== installedGeneration ||
      current.session !== session
    ) {
      return;
    }
    current.unsubscribeInvalidation();
    active = undefined;
    state = "reconnecting";
    publish();
    beginRecovery();
  }

  function clearRecoveryTimer(): void {
    if (recoveryTimer !== undefined) {
      window.clearTimeout(recoveryTimer);
      recoveryTimer = undefined;
    }
  }

  function beginRecovery(): void {
    if (recovery === undefined || state !== "reconnecting") return;
    const epoch = ++recoveryEpoch;
    void attemptRecovery(epoch, 0);
  }

  async function attemptRecovery(epoch: number, attempt: number): Promise<void> {
    if (
      recovery === undefined ||
      epoch !== recoveryEpoch ||
      state !== "reconnecting"
    ) {
      return;
    }
    try {
      const session = await recovery.renew();
      if (epoch !== recoveryEpoch || state !== "reconnecting") {
        session.invalidate();
        return;
      }
      try {
        installSession(session);
      } catch (error) {
        session.invalidate();
        throw error;
      }
    } catch (error) {
      if (epoch !== recoveryEpoch || state !== "reconnecting") return;
      if (
        error instanceof ShellAuthorityRecoveryError &&
        error.disposition === "transient"
      ) {
        const delay =
          RECOVERY_RETRY_DELAYS_MS[
            Math.min(attempt, RECOVERY_RETRY_DELAYS_MS.length - 1)
          ];
        clearRecoveryTimer();
        recoveryTimer = window.setTimeout(() => {
          recoveryTimer = undefined;
          void attemptRecovery(epoch, attempt + 1);
        }, delay);
        return;
      }
      suspend(
        error instanceof ShellAuthorityRecoveryError &&
          error.disposition === "unpaired"
          ? "unpaired"
          : "security_failure",
      );
    }
  }

  function installSession(session: TrustedShellSession): void {
    if (state === "disposed") {
      throw new Error("Stable Shell authority controller is disposed.");
    }
    if (!session.isActive()) {
      throw new ShellAuthorityUnavailableError("reconnecting");
    }
    assertCompatibleOperationSet(commandShape, session.commands, "commands");

    const previous = active;
    recoveryEpoch += 1;
    clearRecoveryTimer();
    const installedGeneration = generation + 1;
    generation = installedGeneration;
    const installed: ActiveGeneration = {
      generation: installedGeneration,
      session,
      unsubscribeInvalidation: () => undefined,
    };
    active = installed;
    state = "active";
    const unsubscribe = session.subscribeInvalidation(() =>
      observeInvalidation(installedGeneration, session),
    );
    if (active === installed) {
      installed.unsubscribeInvalidation = unsubscribe;
    } else {
      unsubscribe();
    }
    previous?.unsubscribeInvalidation();
    previous?.session.invalidate();
    publish();
  }

  function installInitialSession(session: TrustedShellSession): void {
    const installedGeneration = generation;
    const installed: ActiveGeneration = {
      generation: installedGeneration,
      session,
      unsubscribeInvalidation: () => undefined,
    };
    active = installed;
    const unsubscribe = session.subscribeInvalidation(() =>
      observeInvalidation(installedGeneration, session),
    );
    if (active === installed) {
      installed.unsubscribeInvalidation = unsubscribe;
    } else {
      unsubscribe();
    }
  }

  function suspend(reason: "unpaired" | "security_failure"): void {
    if (state === "disposed") return;
    recoveryEpoch += 1;
    clearRecoveryTimer();
    const previous = active;
    active = undefined;
    previous?.unsubscribeInvalidation();
    previous?.session.invalidate();
    state = reason;
    publish();
  }

  function dispose(): void {
    if (state === "disposed") return;
    recoveryEpoch += 1;
    clearRecoveryTimer();
    const previous = active;
    active = undefined;
    previous?.unsubscribeInvalidation();
    previous?.session.invalidate();
    listeners.clear();
    state = "disposed";
    recovery?.dispose();
  }

  const commands = createCommandFacade(currentCommands, commandShape);
  installInitialSession(initialSession);

  return Object.freeze({
    commands,
    snapshot: authoritySnapshot,
    subscribe(listener: (snapshot: ShellAuthoritySnapshot) => void) {
      listeners.add(listener);
      listener(authoritySnapshot());
      return () => listeners.delete(listener);
    },
    installSession,
    suspend,
    dispose,
  });
}

function createCommandFacade(
  resolve: () => ResolvedOperations<TrustedCommandOperations>,
  shape: OperationShape,
): TrustedCommandOperations {
  const facade = createOperationFacade(resolve, shape, new Set(["bindAgenticView"]));
  Object.defineProperty(facade, "bindAgenticView", {
    enumerable: true,
    configurable: false,
    writable: false,
    value(attribution: AgenticViewAttribution): AgenticViewOperations {
      const retainedAttribution = Object.freeze({
        moduleId: attribution.moduleId,
        viewId: attribution.viewId,
      });
      const initial = resolve();
      let boundGeneration = initial.generation;
      let bound = initial.operations.bindAgenticView(retainedAttribution);
      const boundShape = captureOperationShape(bound, "agentic view commands");
      return createOperationFacade(
        () => {
          const current = resolve();
          if (current.generation !== boundGeneration) {
            const replacement = current.operations.bindAgenticView(retainedAttribution);
            assertCompatibleOperationSet(boundShape, replacement, "agentic view commands");
            bound = replacement;
            boundGeneration = current.generation;
          }
          return { generation: boundGeneration, operations: bound };
        },
        boundShape,
      );
    },
  });
  return Object.freeze(facade) as TrustedCommandOperations;
}

function createOperationFacade<T extends object>(
  resolve: () => ResolvedOperations<T>,
  shape: OperationShape,
  omitted = new Set<string>(),
): T {
  const facade: OperationRecord = {};
  for (const key of Object.keys(shape)) {
    if (omitted.has(key)) continue;
    const expected = shape[key];
    if (expected === true) {
      Object.defineProperty(facade, key, {
        enumerable: true,
        configurable: false,
        writable: false,
        value(...args: unknown[]) {
          try {
            const current = resolve().operations as OperationRecord;
            const operation = current[key];
            if (typeof operation !== "function") {
              throw new Error(`Current Shell operation ${key} is unavailable.`);
            }
            return Reflect.apply(operation, current, args);
          } catch (error) {
            return Promise.reject(error);
          }
        },
      });
      continue;
    }
    if (expected !== undefined) {
      Object.defineProperty(facade, key, {
        enumerable: true,
        configurable: false,
        writable: false,
        value: createOperationFacade(
          () => {
            const current = resolve();
            const nested = (current.operations as OperationRecord)[key];
            if (!isOperationRecord(nested)) {
              throw new Error(`Current Shell operation group ${key} is unavailable.`);
            }
            return { generation: current.generation, operations: nested };
          },
          expected,
        ),
      });
      continue;
    }
    throw new Error(`Shell operation shape ${key} is unsupported.`);
  }
  return facade as T;
}

function assertCompatibleOperationSet(
  expected: OperationShape,
  actual: object,
  label: string,
): void {
  const actualRecord = actual as OperationRecord;
  const expectedKeys = Object.keys(expected).sort();
  const actualKeys = Object.keys(actualRecord).sort();
  if (
    expectedKeys.length !== actualKeys.length ||
    expectedKeys.some((key, index) => key !== actualKeys[index])
  ) {
    throw new Error(`Replacement ${label} shape is incompatible.`);
  }
  for (const key of expectedKeys) {
    const expectedValue = expected[key];
    const actualValue = actualRecord[key];
    if (expectedValue === true) {
      if (typeof actualValue !== "function") {
        throw new Error(`Replacement ${label} shape is incompatible.`);
      }
    } else if (expectedValue !== undefined) {
      if (!isOperationRecord(actualValue)) {
        throw new Error(`Replacement ${label} shape is incompatible.`);
      }
      assertCompatibleOperationSet(expectedValue, actualValue, `${label}.${key}`);
    }
  }
}

function captureOperationShape(value: object, label: string): OperationShape {
  const record = value as OperationRecord;
  const shape: Record<string, true | OperationShape> = {};
  for (const key of Object.keys(record)) {
    const operation = record[key];
    if (typeof operation === "function") {
      shape[key] = true;
    } else if (isOperationRecord(operation)) {
      shape[key] = captureOperationShape(operation, `${label}.${key}`);
    } else {
      throw new Error(`Shell operation shape ${label}.${key} is unsupported.`);
    }
  }
  return Object.freeze(shape);
}

function isOperationRecord(value: unknown): value is OperationRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
