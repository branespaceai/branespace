import {
  redeemShellSessionReattachment,
  redeemShellAuthorityHandoff,
  redeemWebShellPresenterHandoff,
  registerShellSessionReattachment,
} from "../bridge/shellAuthorityClient";
import {
  createTrustedShellSession,
  type TrustedShellSession,
} from "../bridge/trustedShellSession";
import type { CapturedLaunchFragment } from "./launchFragment";
import {
  createBrowserTrustedShellReattachmentStore,
  reattachmentRecordFromMaterial,
  signShellSessionReattachmentProof,
  type TrustedShellReattachmentStore,
} from "./trustedShellReattachment";

const BOOTSTRAP_DEADLINE_MS = 10_000;

interface BootstrapOptions {
  apiBase?: string;
  fetchImpl?: typeof fetch;
  shellOrigin?: string;
  reattachmentStore?: TrustedShellReattachmentStore;
}

export type ShellBootstrapResult =
  | { readonly state: "absent" }
  | { readonly state: "failed" }
  | { readonly state: "redeemed"; readonly session: TrustedShellSession };

export async function bootstrapShellSession(
  launch: CapturedLaunchFragment,
  options: BootstrapOptions = {},
): Promise<ShellBootstrapResult> {
  const shellOrigin = options.shellOrigin ?? window.location.origin;
  const reattachmentStore =
    options.reattachmentStore ?? createBrowserTrustedShellReattachmentStore();
  if (launch.state === "absent") {
    return bootstrapReattachedShellSession(
      shellOrigin,
      reattachmentStore,
      options,
    );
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
      { apiBase: options.apiBase, fetchImpl: options.fetchImpl },
    );
    commandAuthorityToken = undefined;
    return { state: "redeemed", session };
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
      { apiBase: options.apiBase, fetchImpl: options.fetchImpl },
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
    // Reattachment is a continuity enhancement. Never discard the already
    // established memory-only trusted session when persistent proof custody
    // is unavailable.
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
