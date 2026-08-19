import {
  redeemShellAuthorityHandoff,
  redeemWebShellPresenterHandoff,
} from "../bridge/shellAuthorityClient";
import {
  createTrustedShellSession,
  type TrustedShellSession,
} from "../bridge/trustedShellSession";
import type { CapturedLaunchFragment } from "./launchFragment";

const BOOTSTRAP_DEADLINE_MS = 10_000;

interface BootstrapOptions {
  apiBase?: string;
  fetchImpl?: typeof fetch;
  shellOrigin?: string;
}

export type ShellBootstrapResult =
  | { readonly state: "absent" }
  | { readonly state: "failed" }
  | { readonly state: "redeemed"; readonly session: TrustedShellSession };

export async function bootstrapShellSession(
  launch: CapturedLaunchFragment,
  options: BootstrapOptions = {},
): Promise<ShellBootstrapResult> {
  if (launch.state === "absent") {
    return { state: "absent" };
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
      options.shellOrigin ?? window.location.origin,
      {
        apiBase: options.apiBase,
        fetchImpl: options.fetchImpl,
        signal: controller.signal,
      },
    );
    presenterSessionKey = presenter.presenterSessionKey;
    presenter.presenterSessionKey = "";
    presenterHandoff = undefined;

    const keyBytes = decodeCanonicalBase64Url32(presenterSessionKey);
    presenterSessionKey = undefined;
    let presenterKey: CryptoKey;
    try {
      presenterKey = await crypto.subtle.importKey(
        "raw",
        keyBytes,
        { name: "HMAC", hash: "SHA-256" },
        false,
        ["sign"],
      );
      assertNonExtractablePresenterKey(presenterKey);
    } finally {
      keyBytes.fill(0);
    }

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
