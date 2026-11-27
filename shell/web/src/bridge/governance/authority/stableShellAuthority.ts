import {
  type ResolvedOperations,
  createCommandFacade,
  assertCompatibleOperationSet,
  captureOperationShape,
  dispatchPluginLifecycleMutation,
  isDefiniteCommandRejection,
} from "./stableCommandFacade";
import type {
  TrustedCommandOperations,
  TrustedShellSession,
} from "./trustedShellSession";
import type {
  FullRestartRecoveryNotice,
  ManagedRuntimeMutationOutcome,
  ManagedRuntimeReconciliationRequest,
  PluginLifecycleMutationResult,
} from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventoryOperations } from "../../../contracts/plugins/pluginSystem";
import {
  ShellAuthorityRecoveryError,
  type ShellAuthorityRecovery,
  type ShellAuthorityRenewal,
} from "./browserBindingRecovery";
import { managedRuntimeVerificationSubject } from "./managedRuntimeVerification";
import { ManagedActivationPreparation, verifiedInterruptedPreparation } from "../preparation/managedActivationPreparation";
import type { RecordPreparationMonitor } from "../../../contracts/plugins/recordPreparation";

export {
  ManagedRuntimeCoordinationRequiredError,
} from "./stableCommandFacade";

export type ShellAuthorityState =
  | "active"
  | "reconnecting"
  | "unpaired"
  | "security_failure"
  | "disposed";

export interface ShellAuthoritySnapshot {
  readonly generation: number;
  readonly state: ShellAuthorityState;
  readonly preferenceScope?: string;
  readonly recoveryNotice?: FullRestartRecoveryNotice;
  readonly recoveryGuidance?: ShellAuthorityRecoveryGuidance;
  readonly preparation?: RecordPreparationMonitor;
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
// One bounded wait for the old Core to drain and its replacement to start.
// Successful renewal of the old generation does not restart this window.
const MANAGED_RECOVERY_WINDOW_MS = 75_000;
const MANAGED_VERIFICATION_RETRY_DELAYS_MS = [250, 1_000, 2_500, 5_000] as const;
const MANAGED_RUNTIME_HELD_GUIDANCE = Object.freeze({
  kind: "managed_runtime_held" as const,
  message:
    "Another Branespace page may still be finishing a plugin update. Wait a moment, then reload this page to verify the current state.",
});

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
  let recoveryRenewalInFlight: Promise<ShellAuthorityRenewal> | undefined;
  let managedRecoveryError:
    | ManagedRuntimeReconciliationPendingError
    | ManagedRuntimeGenerationUnchangedError
    | undefined;
  let managedRecoveryDeadline: number | undefined;
  let managedRecoveryDeadlineTimer: number | undefined;
  let managedRecoveryExpiryError: ManagedRuntimeGenerationUnchangedError | undefined;
  let managedActivationHeld = false;
  let managedMutationInFlight = false;
  let managedReconciliationInFlight = false;
  let pendingRuntimeGenerationId: string | undefined;
  let heldRuntimeHoldId: string | undefined;
  let heldSupervisorLifetimeId: string | undefined;
  let heldRuntimeGenerationId: string | undefined;
  let heldMutationResult: PluginLifecycleMutationResult | undefined;
  let preparation: ManagedActivationPreparation | undefined;
  let siblingPreparation: RecordPreparationMonitor | undefined;
  let heldMutationResponseLost = false;
  let pendingRecoveryNotice: FullRestartRecoveryNotice | undefined;
  let recoveryGuidance: ShellAuthorityRecoveryGuidance | undefined;
  const listeners = new Set<(snapshot: ShellAuthoritySnapshot) => void>();
  const commandShape = captureOperationShape(initialSession.commands, "commands");

  function authoritySnapshot(): ShellAuthoritySnapshot {
    return Object.freeze({
      generation,
      state,
      ...(preparation?.available || siblingPreparation ? { preparation: preparation?.available ?? siblingPreparation } : {}),
      ...(active?.session.preferenceScope === undefined ? {} : { preferenceScope: active.session.preferenceScope }),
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
    const deadline = startManagedRecoveryWindow();
    if (performance.now() >= deadline) {
      expireManagedRecovery();
      return;
    }
    clearRecoveryGuidance();
    managedRecoveryError = undefined;
    const epoch = ++recoveryEpoch;
    clearRecoveryTimer();
    recoveryTimer = window.setTimeout(() => {
      recoveryTimer = undefined;
      void attemptRecovery(epoch, 0);
    }, Math.min(delay, deadline - performance.now()));
  }

  function startManagedRecoveryWindow(): number {
    if (heldMutationResult?.preparationAccepted || preparation?.confirmed || siblingPreparation) return Infinity;
    if (managedRecoveryDeadline === undefined) {
      const windowMs = MANAGED_RECOVERY_WINDOW_MS;
      managedRecoveryDeadline = performance.now() + windowMs;
      managedRecoveryDeadlineTimer = window.setTimeout(expireManagedRecovery, windowMs);
    }
    return managedRecoveryDeadline;
  }

  function expireManagedRecovery(): void {
    if (managedRecoveryDeadlineTimer !== undefined) {
      window.clearTimeout(managedRecoveryDeadlineTimer);
    }
    managedRecoveryDeadlineTimer = undefined;
    clearRecoveryTimer();
    recoveryEpoch += 1;
    if (managedActivationHeld) {
      managedRecoveryError = managedRecoveryExpiryError ??
        new ManagedRuntimeReconciliationPendingError(
          "Branespace runtime reconnection did not become ready in time.",
        );
    } else {
      recoveryGuidance = MANAGED_RUNTIME_HELD_GUIDANCE;
    }
    publish();
  }

  function clearManagedRecoveryDeadline(): void {
    if (managedRecoveryDeadlineTimer !== undefined) {
      window.clearTimeout(managedRecoveryDeadlineTimer);
    }
    managedRecoveryDeadlineTimer = undefined;
    managedRecoveryDeadline = undefined;
    managedRecoveryExpiryError = undefined;
  }

  async function attemptRecovery(epoch: number, attempt: number): Promise<void> {
    if (managedActivationHeld && recoveryRenewalInFlight !== undefined) {
      // A timed-out epoch must retire its reply before a verification retry
      // can request a fresh renewal from the coalescing transport owner.
      await recoveryRenewalInFlight.catch(() => undefined);
    }
    if (
      recovery === undefined ||
      epoch !== recoveryEpoch ||
      state !== "reconnecting"
    ) {
      return;
    }
    if (managedRecoveryDeadline !== undefined && performance.now() >= managedRecoveryDeadline) {
      expireManagedRecovery();
      return;
    }
    managedRecoveryExpiryError = undefined;
    let renewal: Promise<ShellAuthorityRenewal> | undefined;
    try {
      if (preparation && (heldMutationResponseLost || preparation.available)) {
        const previous = preparation;
        const offline = await previous.check().catch(() => false);
        if (epoch !== recoveryEpoch || state !== "reconnecting" || preparation !== previous) return;
        if (previous.confirmed) clearManagedRecoveryDeadline();
        if (offline) {
          beginManagedRolloverRecovery(2_000);
          return;
        }
      }
      renewal = recovery.renew({
        ...(heldRuntimeHoldId === undefined
          ? {}
          : { ownedManagedRuntimeHoldId: heldRuntimeHoldId }),
      });
      recoveryRenewalInFlight = renewal;
      const renewed = await renewal;
      const session = renewed.session;
      if (epoch !== recoveryEpoch || state !== "reconnecting") {
        session.invalidate();
        return;
      }
      if (managedRecoveryDeadline !== undefined && performance.now() >= managedRecoveryDeadline) {
        session.invalidate();
        expireManagedRecovery();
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
        if (error.disposition === "managed_runtime_held") {
          if (siblingPreparation !== error.preparation) {
            siblingPreparation = error.preparation;
            clearManagedRecoveryDeadline();
            publish();
          }
          startManagedRecoveryWindow();
        }
        const delay =
          RECOVERY_RETRY_DELAYS_MS[
            Math.min(attempt, RECOVERY_RETRY_DELAYS_MS.length - 1)
          ];
        clearRecoveryTimer();
        recoveryTimer = window.setTimeout(() => {
          recoveryTimer = undefined;
          void attemptRecovery(epoch, attempt + 1);
        }, managedRecoveryDeadline !== undefined
          ? Math.min(delay, Math.max(0, managedRecoveryDeadline - performance.now()))
          : delay);
        return;
      }
      suspend(
        error instanceof ShellAuthorityRecoveryError &&
          error.disposition === "unpaired"
          ? "unpaired"
          : "security_failure",
      );
    } finally {
      if (recoveryRenewalInFlight === renewal) recoveryRenewalInFlight = undefined;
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
    siblingPreparation = undefined;
    recoveryGuidance = undefined;
    if (!managedActivationHeld) clearManagedRecoveryDeadline();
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
        clearManagedRecoveryDeadline();
        managedRecoveryError = undefined;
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
      const subject = managedRuntimeVerificationSubject(request.options.plugin, request.operation);
      if (request.operation === "activate" && recovery.retainPreparationReceipt) {
        preparation = new ManagedActivationPreparation(subject, (monitor) => {
          try { request.onPreparationAccepted?.(monitor); } catch { /* The observer is disposable. */ }
          publish();
        }, request.onPreparationStop);
      }
      try {
        const holdId = await recovery.armManagedRuntimeHold(
          startingSupervisorLifetimeId,
          startingGenerationId,
          subject,
          ...(preparation ? [preparation.token] : []),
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
          preparation ? { ...request.options, preparationToken: preparation.token } : request.options,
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
      const { preparationReceipt, ...publicResult } = result;
      heldMutationResult = publicResult;
      heldMutationResponseLost = false;
      if (result.preparationAccepted) {
        // Invalidation can start the ordinary reconnect timer before the receipt arrives.
        clearManagedRecoveryDeadline();
        managedRecoveryError = undefined;
        if (preparation) {
          if (preparationReceipt && heldRuntimeHoldId) {
            await recovery.retainPreparationReceipt?.(heldRuntimeHoldId, startingSupervisorLifetimeId, startingGenerationId, preparationReceipt).catch(() => undefined);
          }
          preparation.accept(preparationReceipt);
        } else {
          try { request.onPreparationAccepted?.(); } catch { /* Verification still owns settlement. */ }
        }
      }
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
        clearManagedRecoveryDeadline();
        break;
      }
      if (!heldMutationResult?.preparationAccepted) {
        managedRecoveryExpiryError = new ManagedRuntimeGenerationUnchangedError();
      }
      afterGeneration = candidate.generation;
      retireManagedRecoveryCandidate(candidate);
      candidate = undefined;
      beginManagedRolloverRecovery(
        MANAGED_VERIFICATION_RETRY_DELAYS_MS[
          Math.min(sameGenerationAttempt, MANAGED_VERIFICATION_RETRY_DELAYS_MS.length - 1)
        ],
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
        if (preparation?.confirmed) {
          const interruption = await verifiedInterruptedPreparation(preparation.monitor, preparation.subject,
            candidate.session.commands, candidateRuntimeGenerationId);
          if (interruption === false) throw new ManagedRuntimeReconciliationPendingError("The interrupted plugin update could not be verified.");
          if (interruption && state === "reconnecting" && active === candidate && candidate.session.isActive()) {
            const responseLost = heldMutationResponseLost;
            await releaseManagedRuntimeHold();
            return { resolution: "preparation_interrupted", ...interruption, result: undefined, responseLost };
          }
        }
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
    clearManagedRecoveryDeadline();
    managedActivationHeld = false;
    heldRuntimeHoldId = undefined;
    heldSupervisorLifetimeId = undefined;
    heldRuntimeGenerationId = undefined;
    heldMutationResult = undefined;
    preparation = undefined;
    siblingPreparation = undefined;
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
