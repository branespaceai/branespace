import type {
  ActiveBrowserBindingRecord,
  BrowserBindingStore,
} from "../bootstrap/browserBindingStore";
import {
  BrowserBindingClientError,
  renewBrowserBinding,
} from "./browserBindingClient";
import type { TrustedShellSession } from "./trustedShellSession";

export type ShellAuthorityRecoveryDisposition =
  | "transient"
  | "unpaired"
  | "security_failure";

export interface ShellAuthorityRecovery {
  renew(): Promise<TrustedShellSession>;
  dispose(): void;
}

export class ShellAuthorityRecoveryError extends Error {
  constructor(readonly disposition: ShellAuthorityRecoveryDisposition) {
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
  let inFlight: Promise<TrustedShellSession> | undefined;

  async function renew(): Promise<TrustedShellSession> {
    if (disposed) {
      throw new ShellAuthorityRecoveryError("security_failure");
    }
    if (inFlight !== undefined) return inFlight;
    const operation = (async () => {
      try {
        const renewed = await renewBrowserBinding(binding, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          pageInstanceId: options.pageInstanceId,
        });
        if (disposed) {
          renewed.session.invalidate();
          throw new ShellAuthorityRecoveryError("security_failure");
        }
        return renewed.session;
      } catch (error) {
        if (error instanceof ShellAuthorityRecoveryError) throw error;
        const disposition = recoveryDisposition(error);
        if (disposition === "unpaired") {
          try {
            await store.clearIfMatches(binding.bindingId);
          } catch {
            // The authority result remains definitive even when best-effort
            // local custody cleanup cannot be completed.
          }
        }
        throw new ShellAuthorityRecoveryError(disposition);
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
    dispose() {
      disposed = true;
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
