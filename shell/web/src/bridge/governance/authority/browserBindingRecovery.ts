import type { ActiveBrowserBindingRecord, BrowserBindingStore, ManagedRuntimeHoldRecord, ManagedRuntimeRecoveryNoticeRecord } from "../../../browserBindings/browserBindingStore";
import type { FullRestartRecoveryNotice } from "../../../contracts/plugins/pluginLifecycle";
import { BrowserBindingClientError, renewBrowserBinding } from "./browserBindingClient";
import type { ManagedRuntimeVerificationSubject } from "./managedRuntimeVerification";
import type { TrustedShellSession } from "./trustedShellSession";
import type { RecordPreparationMonitor, RecordPreparationReceipt } from "../../../contracts/plugins/recordPreparation";
import { restorePreparationMonitor } from "../preparation/recordPreparationMonitor";

const RECOVERY_RENEWAL_DEADLINE_MS = 10_000;
export const FULL_RESTART_RECOVERY_MESSAGE =
  "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";

export type ShellAuthorityRecoveryDisposition =
  | "transient"
  | "managed_runtime_held"
  | "unpaired"
  | "security_failure";

export interface ShellAuthorityRenewal {
  readonly session: TrustedShellSession;
  readonly recoveryNotice?: FullRestartRecoveryNotice;
}

export interface ShellAuthorityRecovery {
  renew(options?: {
    readonly ownedManagedRuntimeHoldId?: string;
  }): Promise<ShellAuthorityRenewal>;
  armManagedRuntimeHold(
    supervisorLifetimeId: string,
    runtimeGenerationId: string,
    subject: ManagedRuntimeVerificationSubject,
    preparationToken?: string,
  ): Promise<string>;
  retainPreparationReceipt?(holdId: string, supervisor: string, generation: string, receipt: RecordPreparationReceipt): Promise<void>;
  clearManagedRuntimeHold(
    holdId: string,
    supervisorLifetimeId: string,
    runtimeGenerationId: string,
  ): Promise<void>;
  retireManagedRuntimeHoldAfterSupervisorRestart(
    holdId: string,
    heldSupervisorLifetimeId: string,
    heldRuntimeGenerationId: string,
    currentSupervisorLifetimeId: string,
  ): Promise<FullRestartRecoveryNotice>;
  dispose(): void;
}

export class ShellAuthorityRecoveryError extends Error {
  constructor(readonly disposition: ShellAuthorityRecoveryDisposition, readonly preparation?: RecordPreparationMonitor) {
    super(`Shell authority recovery failed (${disposition}).`);
    this.name = "ShellAuthorityRecoveryError";
  }
}

interface BrowserBindingRecoveryOptions {
  readonly apiBase?: string;
  readonly fetchImpl?: typeof fetch;
  readonly pageInstanceId: string;
}

export function createBrowserBindingRecovery(
  binding: ActiveBrowserBindingRecord,
  store: BrowserBindingStore,
  options: BrowserBindingRecoveryOptions,
): ShellAuthorityRecovery {
  let disposed = false;
  let inFlight: Promise<ShellAuthorityRenewal> | undefined;
  let inFlightController: AbortController | undefined;
  let pendingRenewalRequestId: string | undefined;
  let sharedPreparation: Awaited<ReturnType<typeof restorePreparationMonitor>>;
  async function siblingMonitor(hold: ManagedRuntimeHoldRecord | undefined) {
    if (!hold || sharedPreparation?.holdId !== hold.holdId) {
      sharedPreparation = await restorePreparationMonitor(hold, options.fetchImpl);
    }
    return sharedPreparation?.monitor;
  }

  async function renew(renewalOptions: {
    readonly ownedManagedRuntimeHoldId?: string;
  } = {}): Promise<ShellAuthorityRenewal> {
    if (disposed) {
      throw new ShellAuthorityRecoveryError("security_failure");
    }
    if (inFlight !== undefined) return inFlight;
    const renewalRequestId = pendingRenewalRequestId ?? crypto.randomUUID();
    pendingRenewalRequestId = renewalRequestId;
    const controller = new AbortController();
    inFlightController = controller;
    const deadline = window.setTimeout(
      () => controller.abort(),
      RECOVERY_RENEWAL_DEADLINE_MS,
    );
    const operation = (async () => {
      try {
        const renewed = await renewBrowserBinding(binding, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          pageInstanceId: options.pageInstanceId,
          renewalRequestId,
          signal: controller.signal,
        });
        if (disposed) {
          renewed.session.invalidate();
          pendingRenewalRequestId = undefined;
          throw new ShellAuthorityRecoveryError("security_failure");
        }
        const runtimeGenerationId = renewed.session.runtimeGenerationId;
        const supervisorLifetimeId = renewed.session.supervisorLifetimeId;
        if (
          runtimeGenerationId === undefined ||
          supervisorLifetimeId === undefined
        ) {
          renewed.session.invalidate();
          throw new ShellAuthorityRecoveryError("security_failure");
        }
        let inspection;
        try {
          inspection = await store.inspectManagedRuntimeHold(
            binding,
            supervisorLifetimeId,
            runtimeGenerationId,
          );
        } catch {
          renewed.session.invalidate();
          throw new ShellAuthorityRecoveryError("security_failure");
        }
        if (inspection.state === "full_restart_recovery_notice_pending") {
          pendingRenewalRequestId = undefined;
          return {
            session: renewed.session,
            recoveryNotice: fullRestartRecoveryNotice(
              binding,
              store,
              inspection.notice,
            ),
          };
        }
        if (inspection.state === "supervisor_restarted") {
          let noticeRecord: ManagedRuntimeRecoveryNoticeRecord;
          try {
            noticeRecord =
              await store.retireManagedRuntimeHoldAfterSupervisorRestart(
                binding,
                inspection.hold.holdId,
                inspection.hold.supervisorLifetimeId,
                inspection.hold.runtimeGenerationId,
                supervisorLifetimeId,
              );
          } catch {
            renewed.session.invalidate();
            throw new ShellAuthorityRecoveryError("security_failure");
          }
          pendingRenewalRequestId = undefined;
          return {
            session: renewed.session,
            recoveryNotice: fullRestartRecoveryNotice(
              binding,
              store,
              noticeRecord,
            ),
          };
        }
        if (
          inspection.state !== "not_held" &&
          (inspection.state === "stale_binding_held" ||
            inspection.hold.holdId !==
              renewalOptions.ownedManagedRuntimeHoldId)
        ) {
          renewed.session.invalidate();
          pendingRenewalRequestId = undefined;
          const monitor = inspection.state === "stale_binding_held" ? undefined : await siblingMonitor(inspection.hold);
          throw new ShellAuthorityRecoveryError("managed_runtime_held", monitor);
        }
        pendingRenewalRequestId = undefined;
        return { session: renewed.session };
      } catch (error) {
        if (error instanceof ShellAuthorityRecoveryError) throw error;
        if (disposed) {
          pendingRenewalRequestId = undefined;
          throw new ShellAuthorityRecoveryError("security_failure");
        }
        const disposition = recoveryDisposition(error);
        if (!renewalOptions.ownedManagedRuntimeHoldId && disposition === "transient" && error instanceof BrowserBindingClientError
          && error.status === 502) {
          const hold = await Promise.resolve(store.loadPreparationHold(binding)).catch(() => undefined);
          const monitor = await siblingMonitor(hold);
          if (monitor && !disposed) throw new ShellAuthorityRecoveryError("managed_runtime_held", monitor);
        }
        if (
          !(error instanceof BrowserBindingClientError) ||
          error.code !== "transport_failure"
        ) {
          pendingRenewalRequestId = undefined;
        }
        if (disposition === "unpaired") {
          try {
            await store.clearIfMatches(binding.bindingId);
          } catch {
            // The authority result remains definitive even when best-effort
            // local custody cleanup cannot be completed.
          }
        }
        throw new ShellAuthorityRecoveryError(disposition);
      } finally {
        window.clearTimeout(deadline);
        if (inFlightController === controller) inFlightController = undefined;
      }
    })();
    inFlight = operation;
    try {
      return await operation;
    } finally {
      if (inFlight === operation) inFlight = undefined;
    }
  }

  return Object.freeze({
    renew,
    async armManagedRuntimeHold(
      supervisorLifetimeId: string,
      runtimeGenerationId: string,
      subject: ManagedRuntimeVerificationSubject,
      preparationToken?: string,
    ) {
      if (disposed) {
        throw new ShellAuthorityRecoveryError("security_failure");
      }
      return await store.armManagedRuntimeHold(
        binding,
        supervisorLifetimeId,
        runtimeGenerationId,
        subject,
        preparationToken,
      );
    },
    retainPreparationReceipt: (holdId: string, supervisor: string, generation: string, receipt: RecordPreparationReceipt) =>
      store.retainPreparationReceipt(binding, holdId, supervisor, generation, receipt),
    async clearManagedRuntimeHold(
      holdId: string,
      supervisorLifetimeId: string,
      runtimeGenerationId: string,
    ) {
      await store.clearManagedRuntimeHold(
        binding,
        holdId,
        supervisorLifetimeId,
        runtimeGenerationId,
      );
    },
    async retireManagedRuntimeHoldAfterSupervisorRestart(
      holdId: string,
      heldSupervisorLifetimeId: string,
      heldRuntimeGenerationId: string,
      currentSupervisorLifetimeId: string,
    ) {
      const noticeRecord =
        await store.retireManagedRuntimeHoldAfterSupervisorRestart(
          binding,
          holdId,
          heldSupervisorLifetimeId,
          heldRuntimeGenerationId,
          currentSupervisorLifetimeId,
        );
      return fullRestartRecoveryNotice(binding, store, noticeRecord);
    },
    dispose() {
      disposed = true;
      pendingRenewalRequestId = undefined;
      inFlightController?.abort();
    },
  });
}

export function fullRestartRecoveryNotice(
  binding: ActiveBrowserBindingRecord,
  store: BrowserBindingStore,
  record: ManagedRuntimeRecoveryNoticeRecord,
): FullRestartRecoveryNotice {
  return Object.freeze({
    resolution: "full_restart_recovered",
    message: FULL_RESTART_RECOVERY_MESSAGE,
    async acknowledge() {
      await store.acknowledgeFullRestartRecoveryNotice(
        binding,
        record.holdId,
        record.noticeId,
        record.recoverySupervisorLifetimeId,
      );
    },
  });
}

function recoveryDisposition(error: unknown): ShellAuthorityRecoveryDisposition {
  if (!(error instanceof BrowserBindingClientError)) {
    return "security_failure";
  }
  switch (error.code) {
    case "transport_failure":
    case "challenge_unknown":
    case "challenge_consumed":
    case "expired":
    case "quota_exceeded":
      return "transient";
    case "binding_revoked":
    case "not_found":
      return "unpaired";
    case "coordinator_unavailable":
    default:
      return "security_failure";
  }
}
