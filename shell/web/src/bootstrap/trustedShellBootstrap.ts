import { BrowserBindingClientError, registerBrowserBinding, renewBrowserBinding } from "../bridge/governance/authority/browserBindingClient";
import { createBrowserBindingRecovery, fullRestartRecoveryNotice, type ShellAuthorityRecovery } from "../bridge/governance/authority/browserBindingRecovery";
import { managedRuntimeSubjectVerified } from "../bridge/governance/authority/managedRuntimeVerification";
import { interruptedPreparationMatches } from "../bridge/governance/preparation/managedActivationPreparation";
import { createRecordPreparationMonitor, restorePreparationMonitor } from "../bridge/governance/preparation/recordPreparationMonitor";
import type { RecordPreparationMonitor } from "../contracts/plugins/recordPreparation";
import {
  redeemShellAuthorityHandoff,
  redeemShellSessionReattachment,
  redeemWebShellPresenterHandoff,
  registerShellSessionReattachment,
} from "../bridge/governance/authority/shellAuthorityClient";
import { createTrustedShellSession, type TrustedShellSession } from "../bridge/governance/authority/trustedShellSession";
import { parsePluginRuntime } from "../bridge/plugins/pluginRuntimeInventoryParser";
import { fetchJson } from "../bridge/transport/apiClient";
import {
  createBrowserBindingStore,
  createPendingBrowserBinding,
  type ActiveBrowserBindingRecord,
  type BrowserBindingRecord,
  type BrowserBindingStore,
  type ManagedRuntimeHoldInspection,
  type ManagedRuntimeRecoveryNoticeRecord,
} from "../browserBindings/browserBindingStore";
import type { FullRestartRecoveryNotice } from "../contracts/plugins/pluginLifecycle";
import type { CapturedLaunchFragment } from "./launchFragment";
import {
  createBrowserTrustedShellReattachmentStore,
  reattachmentRecordFromMaterial,
  signShellSessionReattachmentProof,
  type TrustedShellReattachmentStore,
} from "./trustedShellReattachment";

const BOOTSTRAP_DEADLINE_MS = 10_000;
// This identity lives only in this document, never in persisted browser storage.
let documentPageInstanceId: string | undefined;
const RUNTIME_RESTART_REQUIRED_MESSAGE =
  "Branespace is still finishing a plugin update. Wait a moment, then reload this page. If this message returns, quit and reopen Branespace completely.";

type ShellAuthorityBootstrapMode =
  | "installed_binding_v2"
  | "development_reattachment_v1";

interface BootstrapOptions {
  apiBase?: string;
  fetchImpl?: typeof fetch;
  shellOrigin?: string;
  reattachmentStore?: TrustedShellReattachmentStore;
  browserBindingStore?: BrowserBindingStore;
  signal?: AbortSignal;
  authorityMode?: ShellAuthorityBootstrapMode;
}

export type ShellBootstrapResult =
  | { readonly state: "absent" }
  | { readonly state: "failed" }
  | { readonly state: "temporarily_unavailable"; readonly preparation?: { readonly pluginId: string; readonly holdId: string; readonly monitor: RecordPreparationMonitor } }
  | {
      readonly state: "runtime_restart_required";
      readonly message: string;
    }
  | {
      readonly state: "redeemed";
      readonly session: TrustedShellSession;
      readonly interruptedPluginId?: string;
      readonly recovery?: ShellAuthorityRecovery;
      readonly recoveryNotice?: FullRestartRecoveryNotice;
    };

export async function bootstrapShellSession(
  launch: CapturedLaunchFragment,
  options: BootstrapOptions = {},
): Promise<ShellBootstrapResult> {
  const shellOrigin = options.shellOrigin ?? window.location.origin;
  const authorityMode = options.authorityMode ?? "installed_binding_v2";
  const reattachmentStore =
    options.reattachmentStore ?? createBrowserTrustedShellReattachmentStore();
  const browserBindingStore =
    options.browserBindingStore ?? createBrowserBindingStore();
  if (launch.state === "absent") {
    if (authorityMode === "development_reattachment_v1") {
      return bootstrapReattachedShellSession(
        shellOrigin,
        reattachmentStore,
        options,
      );
    }
    const durable = await bootstrapStoredBrowserBinding(
      shellOrigin,
      browserBindingStore,
      options,
    );
    return durable;
  }
  if (launch.state === "invalid") {
    return { state: "failed" };
  }

  const handoffs = launch.consume();
  if (handoffs === undefined) {
    return { state: "failed" };
  }

  let commandHandoff: string | undefined = handoffs.commandHandoff;
  let presenterHandoff: string | undefined = handoffs.presenterHandoff;
  let commandAuthorityToken: string | undefined;
  let presenterSessionKey: string | undefined;
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), BOOTSTRAP_DEADLINE_MS);
  try {
    const command = await redeemShellAuthorityHandoff(commandHandoff, {
      apiBase: options.apiBase,
      fetchImpl: options.fetchImpl,
      signal: controller.signal,
    });
    commandAuthorityToken = command.authorityToken;
    command.authorityToken = "";
    commandHandoff = undefined;

    const presenter = await redeemWebShellPresenterHandoff(
      presenterHandoff,
      commandAuthorityToken,
      shellOrigin,
      {
        apiBase: options.apiBase,
        fetchImpl: options.fetchImpl,
        signal: controller.signal,
      },
    );
    presenterSessionKey = presenter.presenterSessionKey;
    presenter.presenterSessionKey = "";
    presenterHandoff = undefined;

    const presenterKey = await importPresenterKey(presenterSessionKey);
    presenterSessionKey = undefined;
    if (authorityMode === "development_reattachment_v1") {
      const runtimeGenerationId = await developmentRuntimeGeneration(commandAuthorityToken, options, controller.signal);
      await registerReloadReattachmentBestEffort(
        presenter.presenterSessionId,
        commandAuthorityToken,
        shellOrigin,
        reattachmentStore,
        {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: controller.signal,
        },
      );
      const session = createTrustedShellSession(
        commandAuthorityToken,
        {
          presenterSessionId: presenter.presenterSessionId,
          shellOrigin: presenter.shellOrigin,
          actorId: presenter.actorId,
          authorityScope: presenter.authorityScope,
          issuedAt: presenter.issuedAt,
          expiresAt: presenter.expiresAt,
        },
        presenterKey,
        { apiBase: options.apiBase, fetchImpl: options.fetchImpl, runtimeGenerationId },
      );
      commandAuthorityToken = undefined;
      return { state: "redeemed", session };
    }
    const durable = await bootstrapPairedBrowserBinding(
      shellOrigin,
      browserBindingStore,
      presenter.presenterSessionId,
      commandAuthorityToken,
      presenterKey,
      {
        ...options,
        signal: controller.signal,
      },
    );
    commandAuthorityToken = undefined;
    return durable;
  } catch {
    return { state: "failed" };
  } finally {
    window.clearTimeout(deadline);
    commandHandoff = undefined;
    presenterHandoff = undefined;
    commandAuthorityToken = undefined;
    presenterSessionKey = undefined;
  }
}

async function bootstrapPairedBrowserBinding(
  shellOrigin: string,
  store: BrowserBindingStore,
  launchPresenterSessionId: string,
  authorityToken: string,
  launchPresenterKey: CryptoKey,
  options: BootstrapOptions & { signal: AbortSignal },
): Promise<ShellBootstrapResult> {
  const existing = await store.load(shellOrigin);
  if (existing?.state === "active") {
    try {
      return await renewAndRetainBrowserBinding(existing, store, options);
    } catch (error) {
      if (
        !(error instanceof BrowserBindingClientError) ||
        (error.code !== "binding_revoked" && error.code !== "not_found")
      ) {
        throw error;
      }
      // This explicit launch supplies fresh dual-proof pairing authority.
      // Retire only definitively lost custody, never a transient or invalid proof.
      await store.clearIfMatches(existing.bindingId);
    }
  }
  const binding = existing?.state === "pending"
    ? existing
    : await store.claimPending(await createPendingBrowserBinding(shellOrigin));
  if (binding.state === "pending") {
    await registerBrowserBinding(
      binding,
      launchPresenterSessionId,
      authorityToken,
      launchPresenterKey,
      {
        apiBase: options.apiBase,
        fetchImpl: options.fetchImpl,
        signal: options.signal,
      },
    );
  }
  return renewAndRetainBrowserBinding(binding, store, options);
}

async function bootstrapStoredBrowserBinding(
  shellOrigin: string,
  store: BrowserBindingStore,
  options: BootstrapOptions,
): Promise<ShellBootstrapResult> {
  let binding: BrowserBindingRecord | undefined;
  try {
    binding = await store.load(shellOrigin);
  } catch {
    return { state: "failed" };
  }
  if (binding === undefined) return { state: "absent" };
  try {
    return await renewAndRetainBrowserBinding(binding, store, options);
  } catch (error) {
    if (error instanceof BrowserBindingClientError && [
      "transport_failure", "challenge_unknown", "challenge_consumed",
      "expired", "quota_exceeded",
    ].includes(error.code)) {
      // Retry only proof-of-possession renewal of existing custody. Preserve
      // both the key and any managed-runtime hold while Core is unavailable.
      if (binding.state === "active") {
        const hold = await store.loadPreparationHold(binding).catch(() => undefined);
        const preparation = await restorePreparationMonitor(hold, options.fetchImpl);
        if (preparation) return { state: "temporarily_unavailable", preparation };
      }
      return { state: "temporarily_unavailable" };
    }
    if (
      binding.state === "pending" &&
      error instanceof BrowserBindingClientError &&
      error.code === "not_found"
    ) {
      // Pre-commit interruption keeps the same pending key and identities.
      // A later explicit shell.pair launch supplies a fresh registration grant.
      return { state: "absent" };
    }
    if (
      error instanceof BrowserBindingClientError &&
      (error.code === "binding_revoked" || error.code === "not_found")
    ) {
      try {
        await store.clearIfMatches(binding.bindingId);
      } catch {
        // The definitive failure remains closed if cleanup is unavailable.
      }
    }
    return { state: "failed" };
  }
}

async function renewAndRetainBrowserBinding(
  binding: BrowserBindingRecord,
  store: BrowserBindingStore,
  options: BootstrapOptions,
): Promise<ShellBootstrapResult> {
  const pageInstanceId = documentPageInstanceId ??= crypto.randomUUID();
  const renewalController = new AbortController();
  const abortRenewal = () => renewalController.abort();
  if (options.signal?.aborted) {
    abortRenewal();
  } else {
    options.signal?.addEventListener("abort", abortRenewal, { once: true });
  }
  const renewalDeadline = window.setTimeout(
    abortRenewal,
    BOOTSTRAP_DEADLINE_MS,
  );
  let renewed: Awaited<ReturnType<typeof renewBrowserBinding>>;
  try {
    renewed = await renewBrowserBinding(binding, {
      apiBase: options.apiBase,
      fetchImpl: options.fetchImpl,
      signal: renewalController.signal,
      pageInstanceId,
    });
  } finally {
    window.clearTimeout(renewalDeadline);
    options.signal?.removeEventListener("abort", abortRenewal);
    renewalController.abort();
  }
  const active =
    binding.state === "active"
      ? requireMatchingInstallation(binding, renewed.installationId)
      : await store.promote(binding, renewed.installationId);
  const runtimeGenerationId = renewed.session.runtimeGenerationId;
  const supervisorLifetimeId = renewed.session.supervisorLifetimeId;
  if (
    runtimeGenerationId === undefined ||
    supervisorLifetimeId === undefined
  ) {
    renewed.session.invalidate();
    throw new BrowserBindingClientError("protocol_failure");
  }
  let holdInspection: ManagedRuntimeHoldInspection;
  try {
    holdInspection = await store.inspectManagedRuntimeHold(
      active,
      supervisorLifetimeId,
      runtimeGenerationId,
    );
  } catch (error) {
    renewed.session.invalidate();
    throw error;
  }
  if (holdInspection.state === "not_held") {
    return redeemedBrowserBinding(
      renewed.session,
      active,
      store,
      options,
      pageInstanceId,
    );
  }
  if (holdInspection.state === "supervisor_restarted") {
    let noticeRecord: ManagedRuntimeRecoveryNoticeRecord;
    try {
      noticeRecord = await store.retireManagedRuntimeHoldAfterSupervisorRestart(
        active,
        holdInspection.hold.holdId,
        holdInspection.hold.supervisorLifetimeId,
        holdInspection.hold.runtimeGenerationId,
        supervisorLifetimeId,
      );
    } catch (error) {
      renewed.session.invalidate();
      throw error;
    }
    return redeemedBrowserBinding(
      renewed.session,
      active,
      store,
      options,
      pageInstanceId,
      fullRestartRecoveryNotice(active, store, noticeRecord),
      holdInspection.hold.preparation ? holdInspection.hold.subject.pluginId : undefined,
    );
  }
  if (holdInspection.state === "full_restart_recovery_notice_pending") {
    return redeemedBrowserBinding(
      renewed.session,
      active,
      store,
      options,
      pageInstanceId,
      fullRestartRecoveryNotice(active, store, holdInspection.notice),
    );
  }
  if (
    holdInspection.state === "held_same_generation" ||
    holdInspection.state === "stale_binding_held"
  ) {
    renewed.session.invalidate();
    if (holdInspection.state === "held_same_generation") {
      const preparation = await restorePreparationMonitor(holdInspection.hold, options.fetchImpl);
      if (preparation) return { state: "temporarily_unavailable", preparation };
    }
    return {
      state: "runtime_restart_required",
      message: RUNTIME_RESTART_REQUIRED_MESSAGE,
    };
  }
  const verificationController = new AbortController();
  const verificationDeadline = window.setTimeout(
    () => verificationController.abort(),
    BOOTSTRAP_DEADLINE_MS,
  );
  let verified = false;
  let interruptedPluginId: string | undefined;
  try {
    const inventory = await renewed.session.commands.inspectPluginInventory({
      signal: verificationController.signal,
    });
    verified =
      inventory.runtimeGenerationId === runtimeGenerationId &&
      managedRuntimeSubjectVerified(
        inventory,
        holdInspection.hold.subject,
        undefined,
      );
    if (holdInspection.hold.preparation?.requestId || (!verified && holdInspection.hold.preparation)) {
      const monitor = createRecordPreparationMonitor(holdInspection.hold.preparation, options.fetchImpl);
      const native = await monitor.read();
      if (native.phase === "failed" || native.phase === "stopped") {
        verified = interruptedPreparationMatches(inventory, holdInspection.hold.subject, runtimeGenerationId, native);
        if (verified) interruptedPluginId = holdInspection.hold.subject.pluginId;
      }
    }
  } catch {
    verified = false;
  } finally {
    verificationController.abort();
    window.clearTimeout(verificationDeadline);
  }
  if (!verified) {
    renewed.session.invalidate();
    return {
      state: "runtime_restart_required",
      message: RUNTIME_RESTART_REQUIRED_MESSAGE,
    };
  }
  try {
    await store.clearManagedRuntimeHold(
      active,
      holdInspection.hold.holdId,
      holdInspection.hold.supervisorLifetimeId,
      holdInspection.hold.runtimeGenerationId,
    );
  } catch (error) {
    renewed.session.invalidate();
    throw error;
  }
  return redeemedBrowserBinding(renewed.session, active, store, options, pageInstanceId, undefined, interruptedPluginId);
}

function redeemedBrowserBinding(
  session: TrustedShellSession,
  active: ActiveBrowserBindingRecord,
  store: BrowserBindingStore,
  options: BootstrapOptions,
  pageInstanceId: string,
  recoveryNotice?: FullRestartRecoveryNotice,
  interruptedPluginId?: string,
): ShellBootstrapResult {
  return {
    state: "redeemed",
    session,
    ...(interruptedPluginId ? { interruptedPluginId } : {}),
    recovery: createBrowserBindingRecovery(active, store, {
      apiBase: options.apiBase,
      fetchImpl: options.fetchImpl,
      pageInstanceId,
    }),
    ...(recoveryNotice === undefined ? {} : { recoveryNotice }),
  };
}

function requireMatchingInstallation(
  binding: ActiveBrowserBindingRecord,
  installationId: string,
): ActiveBrowserBindingRecord {
  if (binding.installationId !== installationId) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return binding;
}

async function bootstrapReattachedShellSession(
  shellOrigin: string,
  store: TrustedShellReattachmentStore,
  options: BootstrapOptions,
): Promise<ShellBootstrapResult> {
  let stored;
  try {
    stored = await store.load(shellOrigin);
  } catch {
    return { state: "absent" };
  }
  if (stored === undefined) {
    return { state: "absent" };
  }

  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), BOOTSTRAP_DEADLINE_MS);
  let authorityToken: string | undefined;
  let presenterKeyText: string | undefined;
  try {
    const proof = await signShellSessionReattachmentProof(stored, shellOrigin);
    const result = await redeemShellSessionReattachment(proof, shellOrigin, {
      apiBase: options.apiBase,
      fetchImpl: options.fetchImpl,
      signal: controller.signal,
    });
    authorityToken = result.authorityToken;
    result.authorityToken = "";
    presenterKeyText = result.presenterSession.presenterSessionKey;
    result.presenterSession.presenterSessionKey = "";

    const presenterKey = await importPresenterKey(presenterKeyText);
    presenterKeyText = undefined;
    const runtimeGenerationId = await developmentRuntimeGeneration(authorityToken, options, controller.signal);
    const replacement = await reattachmentRecordFromMaterial(result.reattachment);
    try {
      await store.replace(replacement);
    } catch {
      // The active in-memory session remains usable. A later reload will
      // require a fresh host launch if Origin-scoped custody is unavailable.
    }
    const session = createTrustedShellSession(
      authorityToken,
      {
        presenterSessionId: result.presenterSession.presenterSessionId,
        shellOrigin: result.presenterSession.shellOrigin,
        actorId: result.presenterSession.actorId,
        authorityScope: result.presenterSession.authorityScope,
        issuedAt: result.presenterSession.issuedAt,
        expiresAt: result.presenterSession.expiresAt,
      },
      presenterKey,
      { apiBase: options.apiBase, fetchImpl: options.fetchImpl, runtimeGenerationId },
    );
    authorityToken = undefined;
    return { state: "redeemed", session };
  } catch {
    try {
      await store.clearIfMatches(stored.reattachmentId);
    } catch {
      // Failure remains closed even when best-effort stale-record cleanup fails.
    }
    return { state: "failed" };
  } finally {
    window.clearTimeout(deadline);
    authorityToken = undefined;
    presenterKeyText = undefined;
  }
}

async function registerReloadReattachmentBestEffort(
  presenterSessionId: string,
  authorityToken: string,
  shellOrigin: string,
  store: TrustedShellReattachmentStore,
  options: {
    apiBase?: string;
    fetchImpl?: typeof fetch;
    signal?: AbortSignal;
  },
): Promise<void> {
  try {
    const material = await registerShellSessionReattachment(
      presenterSessionId,
      authorityToken,
      shellOrigin,
      options,
    );
    const record = await reattachmentRecordFromMaterial(material);
    await store.replace(record);
  } catch {
    // Development reattachment is a continuity enhancement. Never discard an
    // established memory-only v1 session when persistent custody is unavailable.
  }
}

async function importPresenterKey(value: string): Promise<CryptoKey> {
  const keyBytes = decodeCanonicalBase64Url32(value);
  try {
    const presenterKey = await crypto.subtle.importKey(
      "raw",
      keyBytes,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    assertNonExtractablePresenterKey(presenterKey);
    return presenterKey;
  } finally {
    keyBytes.fill(0);
  }
}

function assertNonExtractablePresenterKey(key: CryptoKey): void {
  const algorithm = key.algorithm as HmacKeyAlgorithm;
  if (
    key.type !== "secret" ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign" ||
    algorithm.name !== "HMAC" ||
    algorithm.hash.name !== "SHA-256"
  ) {
    throw new Error("Web Shell presenter key custody is invalid.");
  }
}

function decodeCanonicalBase64Url32(value: string): Uint8Array<ArrayBuffer> {
  const decoded = atob(value.replace(/-/g, "+").replace(/_/g, "/") + "=");
  if (decoded.length !== 32) {
    throw new Error("Web Shell presenter session key is invalid.");
  }
  const bytes = new Uint8Array(new ArrayBuffer(32));
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}

/** v1 development handoffs lack the generation that v2 renewals already return.
 * Read the existing authenticated runtime projection; it grants no authority.
 */
async function developmentRuntimeGeneration(token: string, options: BootstrapOptions, signal: AbortSignal): Promise<string> {
  return parsePluginRuntime(await fetchJson<unknown>("/api/v1/plugins/runtime", {
    apiBase: options.apiBase, fetchImpl: options.fetchImpl, signal,
    headers: { Authorization: `Bearer ${token}` }, maxResponseBytes: 4_194_304,
  })).generationId;
}
