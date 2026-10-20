import { renewBrowserBinding } from "../governance/authority/browserBindingClient";
import { createBrowserBindingStore, type BrowserBindingStore } from "../../browserBindings/browserBindingStore";
import { ApiClientError } from "../transport/apiClient";
import { RUNTIME_RESTART_UNAVAILABLE } from "./runtimeRestartRequest";

const REQUEST_DEADLINE_MS = 10_000;
const RESTART_DEADLINE_MS = 240_000;

/**
 * Acquire authority only for restart, including while ordinary commands are held.
 * Never clear a lifecycle hold here: normal bootstrap must retire it with proof.
 */
export async function restartBranespace(options: {
  signal?: AbortSignal;
  store?: BrowserBindingStore;
  reload?: () => void;
} = {}): Promise<void> {
  const binding = await (options.store ?? createBrowserBindingStore()).load(window.location.origin);
  if (binding?.state !== "active") {
    throw new Error("Reconnect this browser to Branespace before restarting.");
  }
  const pageInstanceId = crypto.randomUUID();
  const deadline = performance.now() + RESTART_DEADLINE_MS;
  const renew = () => bounded(signal => renewBrowserBinding(binding, { pageInstanceId, signal }), options.signal);
  let initial;
  try {
    initial = (await renew()).session;
  } catch {
    throw new Error("Branespace could not be reached. Restart it from its launcher if it remains unresponsive.");
  }
  const generation = initial.runtimeGenerationId;
  const lifetime = initial.supervisorLifetimeId;
  try {
    if (!generation || !lifetime || !initial.requestRuntimeRestart) {
      throw new Error("This launch does not support managed restart. Restart Branespace from its launcher.");
    }
    try {
      await bounded(signal => initial.requestRuntimeRestart!(signal), options.signal);
    } catch (error) {
      // A definite rejection has no restart effect. Every other response may
      // have been lost after admission: verify replacement without resubmitting.
      if (error instanceof ApiClientError && ([401, 403, 404, 409, 422].includes(error.status ?? 0) ||
        (error.status === 503 && error.detailCode === RUNTIME_RESTART_UNAVAILABLE))) {
        throw new Error(error.status === 409
          ? "Branespace already changed. Close this dialog and try again if a restart is still needed."
          : "Restart was not accepted. Reconnect this browser, or restart Branespace from its launcher.");
      }
    }
  } finally {
    initial.invalidate();
  }
  let attempt = 0;
  while (performance.now() < deadline) {
    await wait(Math.min(5_000, 500 * 2 ** Math.min(attempt++, 4)), options.signal);
    try {
      const current = (await renew()).session;
      const replaced = current.runtimeGenerationId !== undefined &&
        current.supervisorLifetimeId !== undefined &&
        current.runtimeGenerationId !== generation && current.supervisorLifetimeId !== lifetime;
      current.invalidate();
      if (replaced) {
        options.signal?.throwIfAborted();
        (options.reload ?? (() => window.location.reload()))();
        return;
      }
    } catch {
      options.signal?.throwIfAborted();
    }
  }
  throw new Error("The restart could not be verified. It may still be finishing. Reload this page to check, or restart Branespace from its launcher.");
}

async function bounded<T>(operation: (signal: AbortSignal) => Promise<T>, signal?: AbortSignal): Promise<T> {
  signal?.throwIfAborted();
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  const timer = window.setTimeout(abort, REQUEST_DEADLINE_MS);
  try { return await operation(controller.signal); }
  finally {
    window.clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}

function wait(milliseconds: number, signal?: AbortSignal): Promise<void> {
  signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const abort = () => { window.clearTimeout(timer); reject(new DOMException("Aborted", "AbortError")); };
    const timer = window.setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, milliseconds);
    signal?.addEventListener("abort", abort, { once: true });
  });
}
