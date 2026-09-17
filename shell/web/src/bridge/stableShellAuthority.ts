import type {
  AgenticViewAttribution,
  AgenticViewOperations,
} from "../contracts/agentic";
import type {
  TrustedCommandOperations,
  TrustedShellSession,
} from "./trustedShellSession";
import type {
  FullRestartRecoveryNotice,
  ManagedRuntimeMutationOutcome,
  ManagedRuntimeReconciliationRequest,
  PluginLifecycleMutationOptions,
  PluginLifecycleMutationResult,
  PluginLifecycleOperation,
} from "../contracts/pluginLifecycle";
import type { PluginInventoryOperations } from "../contracts/pluginSystem";
import { ApiClientError } from "./apiClient";
import {
  ShellAuthorityRecoveryError,
  type ShellAuthorityRecovery,
} from "./browserBindingRecovery";
import { managedRuntimeVerificationSubject } from "./managedRuntimeVerification";

export type ShellAuthorityState =
  | "active"
  | "reconnecting"
  | "unpaired"
  | "security_failure"
  | "disposed";

export interface ShellAuthoritySnapshot {
  readonly generation: number;
  readonly state: ShellAuthorityState;
  readonly recoveryNotice?: FullRestartRecoveryNotice;
  readonly recoveryGuidance?: ShellAuthorityRecoveryGuidance;
}

export interface ShellAuthorityRecoveryGuidance {
  readonly kind: "managed_runtime_held";
  readonly message: string;
}

export interface StableShellAuthorityController {
  readonly commands: TrustedCommandOperations;
  snapshot(): ShellAuthoritySnapshot;
  subscribe(listener: (snapshot: ShellAuthoritySnapshot) => void): () => void;
  installSession(session: TrustedShellSession): void;
  reconcileManagedRuntime(
    request: ManagedRuntimeReconciliationRequest,
  ): Promise<ManagedRuntimeMutationOutcome>;
  suspend(reason: "unpaired" | "security_failure"): void;
  dispose(): void;
}

interface ActiveGeneration {
  readonly generation: number;
  readonly session: TrustedShellSession;
  readonly recoveryNotice?: FullRestartRecoveryNotice;
  unsubscribeInvalidation: () => void;
}

const RECOVERY_RETRY_DELAYS_MS = [250, 1_000, 2_500, 5_000] as const;
const MANAGED_ROLLOVER_FIRST_RENEWAL_DELAY_MS = 250;
const MANAGED_VERIFICATION_RETRY_DELAYS_MS = [250, 1_000, 2_500, 5_000] as const;
const MANAGED_RUNTIME_HELD_GUIDANCE = Object.freeze({
  kind: "managed_runtime_held" as const,
  message:
    "Another Branespace page may still be finishing a plugin update. Wait a moment, then reload this page to verify the current state.",
});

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

export class ManagedRuntimeReconciliationPendingError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ManagedRuntimeReconciliationPendingError";
  }
}

export class ManagedRuntimeGenerationUnchangedError extends Error {
  constructor() {
    super(
      "The plugin command outcome is unknown and no replacement runtime generation appeared.",
    );
    this.name = "ManagedRuntimeGenerationUnchangedError";
  }
}

export class ManagedRuntimeHoldUnavailableError extends Error {
  constructor() {
    super(
      "Another page already owns plugin runtime reconciliation, or its durable hold could not be stored. No lifecycle mutation was dispatched.",
    );
    this.name = "ManagedRuntimeHoldUnavailableError";
  }
}

export class ManagedRuntimeCoordinationRequiredError extends Error {
  constructor(readonly operation: PluginLifecycleOperation) {
    super(
      `Plugin lifecycle operation ${operation} requires managed runtime coordination.`,
    );
    this.name = "ManagedRuntimeCoordinationRequiredError";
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
  options: { readonly runtimeKind?: "installed" | "development" } = {},
): StableShellAuthorityController {
  if (!initialSession.isActive()) {
    throw new ShellAuthorityUnavailableError("reconnecting");
  }

  let state: ShellAuthorityState = "active";
  let generation = 1;
  let active: ActiveGeneration | undefined;
  let recoveryEpoch = 0;
  let recoveryTimer: number | undefined;
  let managedRecoveryError: ManagedRuntimeReconciliationPendingError | undefined;
  let managedActivationHeld = false;
  let managedMutationInFlight = false;
  let managedReconciliationInFlight = false;
  let pendingRuntimeGenerationId: string | undefined;
  let heldRuntimeHoldId: string | undefined;
  let heldSupervisorLifetimeId: string | undefined;
  let heldRuntimeGenerationId: string | undefined;
  let heldMutationResult: PluginLifecycleMutationResult | undefined;
  let heldMutationResponseLost = false;
  let pendingRecoveryNotice: FullRestartRecoveryNotice | undefined;
  let recoveryGuidance: ShellAuthorityRecoveryGuidance | undefined;
  const listeners = new Set<(snapshot: ShellAuthoritySnapshot) => void>();
  const commandShape = captureOperationShape(initialSession.commands, "commands");

  function authoritySnapshot(): ShellAuthoritySnapshot {
    return Object.freeze({
      generation,
      state,
      ...(pendingRecoveryNotice === undefined
        ? {}
        : { recoveryNotice: pendingRecoveryNotice }),
      ...(recoveryGuidance === undefined ? {} : { recoveryGuidance }),
    });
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
    if (managedMutationInFlight || managedActivationHeld) {
      managedActivationHeld = true;
      heldRuntimeGenerationId ??=
        pendingRuntimeGenerationId ?? session.runtimeGenerationId;
    }
    publish();
    if (managedActivationHeld) beginManagedRolloverRecovery();
    else beginRecovery();
  }

  function clearRecoveryTimer(): void {
    if (recoveryTimer !== undefined) {
      window.clearTimeout(recoveryTimer);
      recoveryTimer = undefined;
    }
  }

  function beginRecovery(): void {
    if (recovery === undefined || state !== "reconnecting") return;
    clearRecoveryGuidance();
    const epoch = ++recoveryEpoch;
    void attemptRecovery(epoch, 0);
  }

  function beginManagedRolloverRecovery(
    delay = MANAGED_ROLLOVER_FIRST_RENEWAL_DELAY_MS,
  ): void {
    if (recovery === undefined || state !== "reconnecting") return;
    clearRecoveryGuidance();
    managedRecoveryError = undefined;
    const epoch = ++recoveryEpoch;
    clearRecoveryTimer();
    recoveryTimer = window.setTimeout(() => {
      recoveryTimer = undefined;
      void attemptRecovery(epoch, 0);
    }, delay);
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
      const renewed = await recovery.renew({
        ...(heldRuntimeHoldId === undefined
          ? {}
          : { ownedManagedRuntimeHoldId: heldRuntimeHoldId }),
      });
      const session = renewed.session;
      if (epoch !== recoveryEpoch || state !== "reconnecting") {
        session.invalidate();
        return;
      }
      try {
        installSession(session, renewed.recoveryNotice);
      } catch (error) {
        session.invalidate();
        throw error;
      }
    } catch (error) {
      if (epoch !== recoveryEpoch || state !== "reconnecting") return;
      if (
        error instanceof ShellAuthorityRecoveryError &&
        (error.disposition === "transient" ||
          error.disposition === "managed_runtime_held")
      ) {
        if (
          (managedActivationHeld ||
            error.disposition === "managed_runtime_held") &&
          attempt >= RECOVERY_RETRY_DELAYS_MS.length
        ) {
          if (managedActivationHeld) {
            managedRecoveryError = new ManagedRuntimeReconciliationPendingError(
              "Branespace runtime reconnection did not become ready in time.",
            );
          } else {
            recoveryGuidance = MANAGED_RUNTIME_HELD_GUIDANCE;
          }
          publish();
          return;
        }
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

  function installSession(
    session: TrustedShellSession,
    recoveryNotice?: FullRestartRecoveryNotice,
  ): void {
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
      ...(recoveryNotice === undefined ? {} : { recoveryNotice }),
      unsubscribeInvalidation: () => undefined,
    };
    active = installed;
    recoveryGuidance = undefined;
    if (!managedActivationHeld && recoveryNotice !== undefined) {
      pendingRecoveryNotice = controllerRecoveryNotice(recoveryNotice);
    }
    managedRecoveryError = undefined;
    state = managedActivationHeld ? "reconnecting" : "active";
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

  async function reconcileManagedRuntime(
    request: ManagedRuntimeReconciliationRequest,
  ): Promise<ManagedRuntimeMutationOutcome> {
    if (managedReconciliationInFlight) {
      throw new Error("Managed runtime reconciliation is already in progress.");
    }
    if (state === "disposed") {
      throw new Error("Stable Shell authority controller is disposed.");
    }
    if (state !== "active" && state !== "reconnecting") {
      throw new ShellAuthorityUnavailableError(state);
    }

    managedReconciliationInFlight = true;
    try {
      if (request.kind === "verification") {
        if (!managedActivationHeld || heldRuntimeGenerationId === undefined) {
          throw new Error("No managed runtime reconciliation is awaiting verification.");
        }
        if (active === undefined) beginManagedRolloverRecovery();
        return await verifyHeldManagedRuntime(request.verify);
      }

      if (recovery === undefined) {
        const current = currentCommands();
        const result = await dispatchPluginLifecycleMutation(
          current.operations,
          request.operation,
          request.options,
        );
        if (result.runtimeReconciliation === "managed_reconnect") {
          throw new Error(
            "Managed runtime reconciliation requires installed Shell recovery.",
          );
        }
        return { result, responseLost: false, resolution: "verified" };
      }

      if (state !== "active" || managedActivationHeld) {
        throw new ShellAuthorityUnavailableError("reconnecting");
      }
      const starting = active;
      if (starting === undefined) {
        throw new ShellAuthorityUnavailableError("reconnecting");
      }
      const startingGenerationId = starting.session.runtimeGenerationId;
      const startingSupervisorLifetimeId = starting.session.supervisorLifetimeId;
      if (
        startingGenerationId === undefined ||
        startingSupervisorLifetimeId === undefined
      ) {
        throw new Error(
          "Installed Shell runtime generation identity is unavailable.",
        );
      }
      pendingRuntimeGenerationId = startingGenerationId;
      managedMutationInFlight = true;
      managedActivationHeld = true;
      heldRuntimeGenerationId = startingGenerationId;
      heldMutationResult = undefined;
      heldMutationResponseLost = false;
      let result: PluginLifecycleMutationResult;
      state = "reconnecting";
      publish();
      try {
        const holdId = await recovery.armManagedRuntimeHold(
          startingSupervisorLifetimeId,
          startingGenerationId,
          managedRuntimeVerificationSubject(request.options.plugin, request.operation),
        );
        if (!managedActivationHeld) {
          throw new ManagedRuntimeHoldUnavailableError();
        }
        heldRuntimeHoldId = holdId;
        heldSupervisorLifetimeId = startingSupervisorLifetimeId;
      } catch {
        clearLocalManagedRuntimeHold();
        beginRecovery();
        throw new ManagedRuntimeHoldUnavailableError();
      }
      if (active !== starting || !starting.session.isActive()) {
        const unavailableState = currentUnavailableState();
        await releaseManagedRuntimeHold();
        throw new ShellAuthorityUnavailableError(unavailableState);
      }
      try {
        result = await dispatchPluginLifecycleMutation(
          starting.session.commands,
          request.operation,
          request.options,
        );
      } catch (error) {
        managedMutationInFlight = false;
        pendingRuntimeGenerationId = undefined;
        if (isDefiniteCommandRejection(error)) {
          await releaseManagedRuntimeHold();
          throw error;
        }
        heldMutationResult = undefined;
        heldMutationResponseLost = true;
        retireActiveForManagedRecovery();
        return await verifyHeldManagedRuntime(request.verify);
      }
      managedMutationInFlight = false;
      pendingRuntimeGenerationId = undefined;

      if (result.runtimeReconciliation === "not_required") {
        await releaseManagedRuntimeHold();
        return { result, responseLost: false, resolution: "verified" };
      }

      if (result.runtimeReconciliation === "manual_development_restart") {
        if (options.runtimeKind === "development") {
          // Durable browser recovery does not imply a runtime supervisor.
          // Keep the proven manual result; an uncertain response never reaches here.
          await releaseManagedRuntimeHold();
          return { result, responseLost: false, resolution: "verified" };
        }
        heldMutationResult = undefined;
        heldMutationResponseLost = true;
        retireActiveForManagedRecovery();
        return await verifyHeldManagedRuntime(request.verify);
      }

      heldRuntimeGenerationId = startingGenerationId;
      heldMutationResult = result;
      heldMutationResponseLost = false;
      retireActiveForManagedRecovery();
      return await verifyHeldManagedRuntime(request.verify);
    } finally {
      managedMutationInFlight = false;
      pendingRuntimeGenerationId = undefined;
      managedReconciliationInFlight = false;
    }
  }

  async function verifyHeldManagedRuntime(
    verify: (
      inventory: PluginInventoryOperations,
      runtimeGenerationId: string,
      result: PluginLifecycleMutationResult | undefined,
    ) => Promise<boolean>,
  ): Promise<ManagedRuntimeMutationOutcome> {
    const expectedPreviousRuntimeGeneration = heldRuntimeGenerationId;
    const expectedSupervisorLifetime = heldSupervisorLifetimeId;
    if (
      expectedPreviousRuntimeGeneration === undefined ||
      expectedSupervisorLifetime === undefined
    ) {
      throw new Error("Managed runtime generation identity is unavailable.");
    }
    let candidate = active;
    let afterGeneration = generation;
    for (
      let sameGenerationAttempt = 0;
      ;
      sameGenerationAttempt += 1
    ) {
      candidate ??= await waitForRecoveredGeneration(afterGeneration);
      const fullRestartOutcome = await recoverAfterFullSupervisorRestart(
        candidate,
        expectedSupervisorLifetime,
      );
      if (fullRestartOutcome !== undefined) return fullRestartOutcome;
      if (
        candidate.session.runtimeGenerationId !== undefined &&
        candidate.session.runtimeGenerationId !== expectedPreviousRuntimeGeneration
      ) {
        break;
      }
      if (
        sameGenerationAttempt >= MANAGED_VERIFICATION_RETRY_DELAYS_MS.length
      ) {
        throw new ManagedRuntimeGenerationUnchangedError();
      }
      afterGeneration = candidate.generation;
      retireManagedRecoveryCandidate(candidate);
      candidate = undefined;
      beginManagedRolloverRecovery(
        MANAGED_VERIFICATION_RETRY_DELAYS_MS[sameGenerationAttempt],
      );
    }

    for (
      let verificationAttempt = 0;
      ;
      verificationAttempt += 1
    ) {
      let verified = false;
      const candidateRuntimeGenerationId = candidate.session.runtimeGenerationId;
      if (candidateRuntimeGenerationId === undefined) {
        throw new ManagedRuntimeReconciliationPendingError(
          "Replacement runtime generation identity is unavailable.",
        );
      }
      try {
        verified = await verify(
          candidate.session.commands,
          candidateRuntimeGenerationId,
          heldMutationResult,
        );
      } catch {
        verified = false;
      }
      if (
        verified &&
        state === "reconnecting" &&
        active === candidate &&
        candidate.session.isActive()
      ) {
        const outcome = {
          result: heldMutationResult,
          responseLost: heldMutationResponseLost,
          resolution: "verified" as const,
        };
        await releaseManagedRuntimeHold();
        return outcome;
      }
      if (
        verificationAttempt >= MANAGED_VERIFICATION_RETRY_DELAYS_MS.length
      ) {
        throw new ManagedRuntimeReconciliationPendingError(
          "The refreshed plugin inventory did not verify runtime reconciliation.",
        );
      }
      if (active !== candidate || !candidate.session.isActive()) {
        afterGeneration = candidate.generation;
        candidate = await waitForRecoveredGeneration(afterGeneration);
        const fullRestartOutcome = await recoverAfterFullSupervisorRestart(
          candidate,
          expectedSupervisorLifetime,
        );
        if (fullRestartOutcome !== undefined) return fullRestartOutcome;
        if (
          candidate.session.runtimeGenerationId === undefined ||
          candidate.session.runtimeGenerationId === expectedPreviousRuntimeGeneration
        ) {
          throw new ManagedRuntimeReconciliationPendingError(
            "The replacement Branespace runtime generation is not yet available.",
          );
        }
        continue;
      }
      await waitForManagedVerificationRetry(
        MANAGED_VERIFICATION_RETRY_DELAYS_MS[verificationAttempt],
      );
    }
  }

  async function recoverAfterFullSupervisorRestart(
    candidate: ActiveGeneration,
    expectedSupervisorLifetime: string,
  ): Promise<ManagedRuntimeMutationOutcome | undefined> {
    const candidateSupervisorLifetime =
      candidate.session.supervisorLifetimeId;
    if (candidateSupervisorLifetime === undefined) {
      throw new ManagedRuntimeReconciliationPendingError(
        "Replacement supervisor lifetime identity is unavailable.",
      );
    }
    if (candidateSupervisorLifetime === expectedSupervisorLifetime) {
      return undefined;
    }
    if (
      state !== "reconnecting" ||
      active !== candidate ||
      !candidate.session.isActive()
    ) {
      throw new ManagedRuntimeReconciliationPendingError(
        "Replacement Branespace authority is not yet ready.",
      );
    }
    if (recovery === undefined) {
      throw new ManagedRuntimeReconciliationPendingError(
        "Installed Shell recovery is unavailable.",
      );
    }
    const heldHoldId = heldRuntimeHoldId;
    const heldGeneration = heldRuntimeGenerationId;
    if (heldHoldId === undefined || heldGeneration === undefined) {
      throw new ManagedRuntimeHoldUnavailableError();
    }
    const recoveryNotice =
      candidate.recoveryNotice ??
      (await recovery.retireManagedRuntimeHoldAfterSupervisorRestart(
        heldHoldId,
        expectedSupervisorLifetime,
        heldGeneration,
        candidateSupervisorLifetime,
      ));
    const visibleRecoveryNotice = controllerRecoveryNotice(recoveryNotice);
    clearLocalManagedRuntimeHold();
    if (
      state === "reconnecting" &&
      active === candidate &&
      candidate.session.isActive()
    ) {
      pendingRecoveryNotice = visibleRecoveryNotice;
      state = "active";
      publish();
    }
    return {
      result: undefined,
      responseLost: true,
      resolution: "full_restart_recovered",
      recoveryNotice: visibleRecoveryNotice,
    };
  }

  function controllerRecoveryNotice(
    source: FullRestartRecoveryNotice,
  ): FullRestartRecoveryNotice {
    let notice: FullRestartRecoveryNotice;
    notice = Object.freeze({
      resolution: "full_restart_recovered",
      message: source.message,
      async acknowledge() {
        await source.acknowledge();
        if (pendingRecoveryNotice === notice) {
          pendingRecoveryNotice = undefined;
          publish();
        }
      },
    });
    return notice;
  }

  function retireManagedRecoveryCandidate(candidate: ActiveGeneration): void {
    if (active !== candidate) return;
    active = undefined;
    candidate.unsubscribeInvalidation();
    candidate.session.invalidate();
    state = "reconnecting";
    publish();
  }

  function retireActiveForManagedRecovery(): void {
    const previous = active;
    if (previous !== undefined) {
      active = undefined;
      previous.unsubscribeInvalidation();
      previous.session.invalidate();
      state = "reconnecting";
      publish();
    }
    beginManagedRolloverRecovery();
  }

  async function releaseManagedRuntimeHold(): Promise<void> {
    const heldHoldId = heldRuntimeHoldId;
    const heldSupervisor = heldSupervisorLifetimeId;
    const heldGeneration = heldRuntimeGenerationId;
    if (
      heldHoldId === undefined ||
      heldSupervisor === undefined ||
      heldGeneration === undefined
    ) {
      throw new ManagedRuntimeHoldUnavailableError();
    }
    try {
      await recovery?.clearManagedRuntimeHold(
        heldHoldId,
        heldSupervisor,
        heldGeneration,
      );
    } catch {
      throw new ManagedRuntimeReconciliationPendingError(
        "The managed runtime hold could not be cleared durably. Protected commands remain locked.",
      );
    }
    if (
      heldRuntimeHoldId !== heldHoldId ||
      heldSupervisorLifetimeId !== heldSupervisor ||
      heldRuntimeGenerationId !== heldGeneration
    ) {
      return;
    }
    clearLocalManagedRuntimeHold();
    const current = active;
    if (
      state === "reconnecting" &&
      current !== undefined &&
      current.session.isActive()
    ) {
      state = "active";
      publish();
    }
  }

  function clearLocalManagedRuntimeHold(): void {
    managedActivationHeld = false;
    heldRuntimeHoldId = undefined;
    heldSupervisorLifetimeId = undefined;
    heldRuntimeGenerationId = undefined;
    heldMutationResult = undefined;
    heldMutationResponseLost = false;
    managedRecoveryError = undefined;
  }

  function clearRecoveryGuidance(): void {
    if (recoveryGuidance === undefined) return;
    recoveryGuidance = undefined;
    publish();
  }

  function currentUnavailableState(): Exclude<ShellAuthorityState, "active"> {
    return state === "active" ? "reconnecting" : state;
  }

  function waitForManagedVerificationRetry(delay: number): Promise<void> {
    return new Promise((resolve) => window.setTimeout(resolve, delay));
  }

  function waitForRecoveredGeneration(
    afterGeneration: number,
  ): Promise<ActiveGeneration> {
    return new Promise((resolve, reject) => {
      let settled = false;
      const finish = (result: ActiveGeneration | Error) => {
        if (settled) return;
        settled = true;
        listeners.delete(observe);
        if (result instanceof Error) reject(result);
        else resolve(result);
      };
      const observe = (snapshot: ShellAuthoritySnapshot) => {
        if (managedActivationHeld && managedRecoveryError !== undefined) {
          finish(managedRecoveryError);
          return;
        }
        const current = active;
        if (
          snapshot.state === "reconnecting" &&
          snapshot.generation > afterGeneration &&
          current?.generation === snapshot.generation &&
          current.session.isActive()
        ) {
          finish(current);
          return;
        }
        if (
          snapshot.state === "unpaired" ||
          snapshot.state === "security_failure" ||
          snapshot.state === "disposed"
        ) {
          finish(new ShellAuthorityUnavailableError(snapshot.state));
        }
      };
      listeners.add(observe);
      observe(authoritySnapshot());
    });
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
    clearLocalManagedRuntimeHold();
    recoveryGuidance = undefined;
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
    clearLocalManagedRuntimeHold();
    recoveryGuidance = undefined;
    state = "disposed";
    publish();
    listeners.clear();
    recovery?.dispose();
    pendingRecoveryNotice = undefined;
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
    reconcileManagedRuntime,
    suspend,
    dispose,
  });
}

function isDefiniteCommandRejection(error: unknown): boolean {
  return (
    error instanceof ApiClientError &&
    error.status !== undefined &&
    [400, 401, 403, 404, 405, 409, 413, 415, 422].includes(error.status)
  );
}

function dispatchPluginLifecycleMutation(
  commands: TrustedCommandOperations,
  operation: PluginLifecycleOperation,
  options: PluginLifecycleMutationOptions,
): Promise<PluginLifecycleMutationResult> {
  switch (operation) {
    case "install":
      return commands.installPlugin(options);
    case "enable":
      return commands.enablePlugin(options);
    case "disable":
      return commands.disablePlugin(options);
    case "activate":
      return commands.activatePlugin(options);
  }
}

function createCommandFacade(
  resolve: () => ResolvedOperations<TrustedCommandOperations>,
  shape: OperationShape,
): TrustedCommandOperations {
  const coordinatedLifecycleOperations = [
    "installPlugin",
    "enablePlugin",
    "disablePlugin",
    "activatePlugin",
  ] as const;
  const facade = createOperationFacade(
    resolve,
    shape,
    new Set(["bindAgenticView", ...coordinatedLifecycleOperations]),
  );
  for (const [key, operation] of [
    ["installPlugin", "install"],
    ["enablePlugin", "enable"],
    ["disablePlugin", "disable"],
    ["activatePlugin", "activate"],
  ] as const) {
    Object.defineProperty(facade, key, {
      enumerable: true,
      configurable: false,
      writable: false,
      value() {
        return Promise.reject(
          new ManagedRuntimeCoordinationRequiredError(operation),
        );
      },
    });
  }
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
