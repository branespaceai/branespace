import type {
  BrowserBindingRecord,
  PendingBrowserBindingRecord,
} from "../bootstrap/browserBindingStore";
import { BROWSER_BINDING_CREDENTIAL_SCHEMA } from "../bootstrap/browserBindingStore";
import { createTrustedShellSession, type TrustedShellSession } from "./trustedShellSession";

const PROTOCOL_VERSION = 2;
const MAX_RESPONSE_BYTES = 64 * 1024;
const NO_STORE_DIRECTIVE = /(?:^|,)\s*no-store\s*(?:,|$)/i;
const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CANONICAL_UUID_V4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CANONICAL_MICROSECOND_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;
const CANONICAL_BASE64URL = /^[A-Za-z0-9_-]+$/;
const HMAC_SHA256 = /^hmac-sha256:([0-9a-f]{64})$/;

const ERROR_CONTRACT = {
  invalid_request: [400, "The browser-binding request is invalid."],
  schema_unsupported: [400, "The browser-binding schema is unsupported."],
  authority_required: [401, "Current command authority is required."],
  proof_invalid: [401, "The browser-binding proof is invalid."],
  origin_mismatch: [403, "The trusted Shell origin is required."],
  binding_revoked: [403, "The browser binding is unavailable."],
  pairing_not_authorized: [403, "Trusted pairing authority is required."],
  not_found: [404, "The browser binding was not found."],
  route_not_found: [404, "The browser-binding route was not found."],
  method_unsupported: [405, "The browser-binding method is unsupported."],
  challenge_unknown: [404, "The browser-binding challenge is unknown."],
  challenge_consumed: [409, "The browser-binding challenge was already consumed."],
  idempotency_conflict: [409, "The request identity conflicts."],
  registration_conflict: [409, "The browser-binding registration conflicts."],
  registration_committed: [409, "The browser-binding registration is committed."],
  registration_grant_consumed: [
    409,
    "The registration grant was already consumed.",
  ],
  expired: [410, "The browser-binding challenge expired."],
  media_type_unsupported: [415, "Content-Type application/json is required."],
  host_misdirected: [421, "The Shell proxy host is misdirected."],
  quota_exceeded: [429, "The browser-binding quota was exceeded."],
  coordinator_unavailable: [503, "Browser-binding authority is unavailable."],
} as const;

export type BrowserBindingProtocolErrorCode = keyof typeof ERROR_CONTRACT;
export type BrowserBindingClientErrorCode =
  | BrowserBindingProtocolErrorCode
  | "transport_failure"
  | "protocol_failure";

interface BrowserBindingClientOptions {
  readonly apiBase?: string;
  readonly fetchImpl?: typeof fetch;
  readonly signal?: AbortSignal;
}

interface BrowserBindingSessionOptions extends BrowserBindingClientOptions {
  readonly pageInstanceId: string;
  readonly renewalRequestId?: string;
}

export type BrowserPairingTarget =
  | "default"
  | "safari"
  | "chrome"
  | "firefox"
  | "edge";

export type BrowserBindingRevocationReason =
  | "user_requested"
  | "key_lost"
  | "origin_rebound"
  | "installation_replaced"
  | "credential_migrated";

export interface BrowserBindingInventoryItem {
  readonly bindingId: string;
  readonly credentialSchema: typeof BROWSER_BINDING_CREDENTIAL_SCHEMA;
  readonly shellOrigin: string;
  readonly lifecycleState: "active" | "revoked";
  readonly registeredAt: string;
  readonly revokedAt?: string;
  readonly lastUsedAt?: string;
}

export interface BrowserPairingResult {
  readonly pairingRequestId: string;
  readonly pairingLaunchId: string;
  readonly trustedLaunchUrl: string;
  readonly expiresAt: string;
}

export interface BrowserBindingRevocationResult {
  readonly revocationRequestId: string;
  readonly bindingId: string;
  readonly reasonCode: BrowserBindingRevocationReason;
  readonly revokedAt: string;
}

export interface BrowserBindingOperations {
  currentBrowserBindingId(): Promise<string | undefined>;
  pairBrowserProfile(target: BrowserPairingTarget): Promise<BrowserPairingResult>;
  listBrowserBindings(): Promise<readonly BrowserBindingInventoryItem[]>;
  revokeBrowserBinding(
    bindingId: string,
    reason: BrowserBindingRevocationReason,
  ): Promise<BrowserBindingRevocationResult>;
}

export interface BrowserBindingOperationsCustody {
  readonly operations: BrowserBindingOperations;
  dispose(): void;
}

export interface BrowserBindingRegistrationResult {
  readonly state: "registered" | "already_committed";
}

export interface BrowserBindingRenewalResult {
  readonly bindingId: string;
  readonly installationId: string;
  readonly session: TrustedShellSession;
}

export class BrowserBindingClientError extends Error {
  constructor(
    readonly code: BrowserBindingClientErrorCode,
    readonly status?: number,
  ) {
    super(`Browser-binding operation failed (${code}).`);
    this.name = "BrowserBindingClientError";
  }
}

export async function registerBrowserBinding(
  pending: PendingBrowserBindingRecord,
  launchPresenterSessionId: string,
  authorityToken: string,
  launchPresenterKey: CryptoKey,
  options: BrowserBindingClientOptions = {},
): Promise<BrowserBindingRegistrationResult> {
  requireUuid(pending.bindingId);
  requireUuid(pending.registrationRequestId);
  requireUuid(launchPresenterSessionId);
  requireOpaqueToken(authorityToken);
  requireSigningKey(pending.privateKey, "ECDSA");
  requireSigningKey(launchPresenterKey, "HMAC");

  let challengePayload: unknown;
  try {
    challengePayload = await postBindingJson(
      "/api/v2/shell/browser-bindings/registration-challenges",
      {
        schema: "shell.browser_binding.registration_challenge_request.v2",
        version: PROTOCOL_VERSION,
        binding_id: pending.bindingId,
        registration_request_id: pending.registrationRequestId,
        launch_presenter_session_id: launchPresenterSessionId,
        credential_schema: BROWSER_BINDING_CREDENTIAL_SCHEMA,
        public_spki_base64url: pending.publicSpkiBase64url,
      },
      [200, 201],
      {
        ...options,
        headers: { Authorization: `Bearer ${authorityToken}` },
      },
    );
  } catch (error) {
    if (
      error instanceof BrowserBindingClientError &&
      error.code === "registration_committed"
    ) {
      return { state: "already_committed" };
    }
    throw error;
  }

  const challenge = parseChallenge(
    challengePayload,
    "shell.browser_binding.registration_challenge_result.v2",
    "registration_request_id",
    pending.bindingId,
    pending.registrationRequestId,
  );
  const signingInput = decodeCanonicalBase64Url(challenge.signingInputBase64url);
  try {
    const [ecdsaSignature, launchMac] = await Promise.all([
      crypto.subtle.sign(
        { name: "ECDSA", hash: "SHA-256" },
        pending.privateKey,
        signingInput,
      ),
      crypto.subtle.sign("HMAC", launchPresenterKey, signingInput),
    ]);
    const ecdsaBytes = new Uint8Array(ecdsaSignature);
    const macBytes = new Uint8Array(launchMac);
    if (ecdsaBytes.byteLength !== 64 || macBytes.byteLength !== 32) {
      throw new BrowserBindingClientError("protocol_failure");
    }
    let resultPayload: unknown;
    try {
      resultPayload = await postBindingJson(
        "/api/v2/shell/browser-bindings/registrations",
        {
          schema: "shell.browser_binding.registration_proof.v2",
          version: PROTOCOL_VERSION,
          challenge_id: challenge.challengeId,
          binding_id: pending.bindingId,
          launch_presenter_session_id: launchPresenterSessionId,
          ecdsa_signature_base64url: encodeBase64Url(ecdsaBytes),
          launch_presenter_mac: `hmac-sha256:${lowercaseHex(macBytes)}`,
        },
        [200, 201],
        {
          ...options,
          headers: { Authorization: `Bearer ${authorityToken}` },
        },
      );
    } catch (error) {
      if (
        error instanceof BrowserBindingClientError &&
        error.code === "registration_committed"
      ) {
        return { state: "already_committed" };
      }
      throw error;
    }
    parseRegistrationResult(resultPayload, pending);
    return { state: "registered" };
  } finally {
    signingInput.fill(0);
  }
}

export async function renewBrowserBinding(
  binding: BrowserBindingRecord,
  options: BrowserBindingSessionOptions,
): Promise<BrowserBindingRenewalResult> {
  requireUuid(binding.bindingId);
  requireUuid(options.pageInstanceId);
  requireSigningKey(binding.privateKey, "ECDSA");
  const renewalRequestId = requireUuid(
    options.renewalRequestId ?? crypto.randomUUID(),
  );
  const path = `/api/v2/shell/browser-bindings/${binding.bindingId}`;
  const challengePayload = await postBindingJson(
    `${path}/renewal-challenges`,
    {
      schema: "shell.browser_binding.renewal_challenge_request.v2",
      version: PROTOCOL_VERSION,
      binding_id: binding.bindingId,
      page_instance_id: options.pageInstanceId,
      renewal_request_id: renewalRequestId,
    },
    [200, 201],
    options,
  );
  const challenge = parseChallenge(
    challengePayload,
    "shell.browser_binding.renewal_challenge_result.v2",
    "renewal_request_id",
    binding.bindingId,
    renewalRequestId,
  );
  const signingInput = decodeCanonicalBase64Url(challenge.signingInputBase64url);
  try {
    const signature = new Uint8Array(
      await crypto.subtle.sign(
        { name: "ECDSA", hash: "SHA-256" },
        binding.privateKey,
        signingInput,
      ),
    );
    if (signature.byteLength !== 64) {
      throw new BrowserBindingClientError("protocol_failure");
    }
    const payload = await postBindingJson(
      `${path}/renewals`,
      {
        schema: "shell.browser_binding.renewal_proof.v2",
        version: PROTOCOL_VERSION,
        challenge_id: challenge.challengeId,
        binding_id: binding.bindingId,
        ecdsa_signature_base64url: encodeBase64Url(signature),
      },
      [200, 201],
      options,
    );
    return await parseRenewalResult(payload, binding, options);
  } finally {
    signingInput.fill(0);
  }
}

export function createBrowserBindingOperations(
  binding: BrowserBindingRecord,
  pageInstanceId: string,
  authorityToken: string,
  options: BrowserBindingClientOptions = {},
): BrowserBindingOperationsCustody {
  requireUuid(binding.bindingId);
  requireUuid(pageInstanceId);
  requireSigningKey(binding.privateKey, "ECDSA");
  let retainedAuthorityToken: string | undefined =
    requireOpaqueToken(authorityToken);

  function currentAuthorityToken(): string {
    if (retainedAuthorityToken === undefined) {
      throw new BrowserBindingClientError("authority_required", 401);
    }
    return retainedAuthorityToken;
  }

  const operations: BrowserBindingOperations = Object.freeze({
    async currentBrowserBindingId() {
      return binding.bindingId;
    },
    pairBrowserProfile(target: BrowserPairingTarget) {
      return pairBrowserProfile(
        binding,
        pageInstanceId,
        currentAuthorityToken(),
        target,
        options,
      );
    },
    listBrowserBindings() {
      return listBrowserBindings(
        binding,
        pageInstanceId,
        currentAuthorityToken(),
        options,
      );
    },
    revokeBrowserBinding(
      targetBindingId: string,
      reason: BrowserBindingRevocationReason,
    ) {
      return revokeBrowserBinding(
        binding,
        pageInstanceId,
        currentAuthorityToken(),
        targetBindingId,
        reason,
        options,
      );
    },
  });
  authorityToken = "";
  return Object.freeze({
    operations,
    dispose() {
      retainedAuthorityToken = undefined;
    },
  });
}

async function pairBrowserProfile(
  binding: BrowserBindingRecord,
  pageInstanceId: string,
  authorityToken: string,
  target: BrowserPairingTarget,
  options: BrowserBindingClientOptions,
): Promise<BrowserPairingResult> {
  if (!["default", "safari", "chrome", "firefox", "edge"].includes(target)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const requestId = crypto.randomUUID();
  const path = `/api/v2/shell/browser-bindings/${binding.bindingId}`;
  const challengePayload = await postBindingJson(
    `${path}/pairing-challenges`,
    {
      schema: "shell.browser_binding.pairing_challenge_request.v2",
      version: PROTOCOL_VERSION,
      binding_id: binding.bindingId,
      page_instance_id: pageInstanceId,
      pairing_request_id: requestId,
      target_browser: target,
    },
    [200, 201],
    { ...options, headers: { Authorization: `Bearer ${authorityToken}` } },
  );
  const challenge = parseChallenge(
    challengePayload,
    "shell.browser_binding.pairing_challenge_result.v2",
    "pairing_request_id",
    binding.bindingId,
    requestId,
  );
  const payload = await postBindingProof(
    `${path}/pairings`,
    "shell.browser_binding.pairing_proof.v2",
    challenge,
    binding,
    authorityToken,
    options,
  );
  return parsePairingResult(payload, binding.shellOrigin, requestId);
}

async function listBrowserBindings(
  binding: BrowserBindingRecord,
  pageInstanceId: string,
  authorityToken: string,
  options: BrowserBindingClientOptions,
): Promise<readonly BrowserBindingInventoryItem[]> {
  const requestId = crypto.randomUUID();
  const challenge = await createManagementChallenge(
    binding,
    pageInstanceId,
    authorityToken,
    requestId,
    "inventory",
    "",
    "",
    options,
  );
  const payload = await postBindingProof(
    `/api/v2/shell/browser-bindings/${binding.bindingId}/inventory`,
    "shell.browser_binding.inventory_proof.v2",
    challenge,
    binding,
    authorityToken,
    options,
  );
  return parseInventoryResult(payload);
}

async function revokeBrowserBinding(
  binding: BrowserBindingRecord,
  pageInstanceId: string,
  authorityToken: string,
  targetBindingId: string,
  reason: BrowserBindingRevocationReason,
  options: BrowserBindingClientOptions,
): Promise<BrowserBindingRevocationResult> {
  requireUuid(targetBindingId);
  if (
    ![
      "user_requested",
      "key_lost",
      "origin_rebound",
      "installation_replaced",
      "credential_migrated",
    ].includes(reason)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const requestId = crypto.randomUUID();
  const challenge = await createManagementChallenge(
    binding,
    pageInstanceId,
    authorityToken,
    requestId,
    "revocation",
    targetBindingId,
    reason,
    options,
  );
  const payload = await postBindingProof(
    `/api/v2/shell/browser-bindings/${binding.bindingId}/revocations`,
    "shell.browser_binding.revocation_proof.v2",
    challenge,
    binding,
    authorityToken,
    options,
  );
  return parseRevocationResult(payload, targetBindingId, requestId, reason);
}

interface BindingChallenge {
  readonly challengeId: string;
  readonly signingInputBase64url: string;
}

async function createManagementChallenge(
  binding: BrowserBindingRecord,
  pageInstanceId: string,
  authorityToken: string,
  requestId: string,
  operation: "inventory" | "revocation",
  targetBindingId: string,
  reasonCode: "" | BrowserBindingRevocationReason,
  options: BrowserBindingClientOptions,
): Promise<BindingChallenge> {
  const payload = await postBindingJson(
    `/api/v2/shell/browser-bindings/${binding.bindingId}/management-challenges`,
    {
      schema: "shell.browser_binding.management_challenge_request.v2",
      version: PROTOCOL_VERSION,
      binding_id: binding.bindingId,
      page_instance_id: pageInstanceId,
      management_request_id: requestId,
      operation,
      target_binding_id: targetBindingId,
      reason_code: reasonCode,
    },
    [200, 201],
    { ...options, headers: { Authorization: `Bearer ${authorityToken}` } },
  );
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "challenge_id",
      "binding_id",
      "management_request_id",
      "operation",
      "signing_input_base64url",
      "issued_at",
      "expires_at",
    ]) ||
    payload.schema !== "shell.browser_binding.management_challenge_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.binding_id !== binding.bindingId ||
    payload.management_request_id !== requestId ||
    payload.operation !== operation ||
    typeof payload.challenge_id !== "string" ||
    !CANONICAL_UUID.test(payload.challenge_id) ||
    typeof payload.signing_input_base64url !== "string" ||
    !isCanonicalBase64Url(payload.signing_input_base64url) ||
    !isOrderedMicrosecondRange(payload.issued_at, payload.expires_at, 30_000)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return {
    challengeId: payload.challenge_id,
    signingInputBase64url: payload.signing_input_base64url,
  };
}

async function postBindingProof(
  path: string,
  schema: string,
  challenge: BindingChallenge,
  binding: BrowserBindingRecord,
  authorityToken: string,
  options: BrowserBindingClientOptions,
): Promise<unknown> {
  const signingInput = decodeCanonicalBase64Url(
    challenge.signingInputBase64url,
  );
  try {
    const signature = new Uint8Array(
      await crypto.subtle.sign(
        { name: "ECDSA", hash: "SHA-256" },
        binding.privateKey,
        signingInput,
      ),
    );
    if (signature.byteLength !== 64) {
      throw new BrowserBindingClientError("protocol_failure");
    }
    return await postBindingJson(
      path,
      {
        schema,
        version: PROTOCOL_VERSION,
        challenge_id: challenge.challengeId,
        binding_id: binding.bindingId,
        ecdsa_signature_base64url: encodeBase64Url(signature),
      },
      [200, 201],
      { ...options, headers: { Authorization: `Bearer ${authorityToken}` } },
    );
  } finally {
    signingInput.fill(0);
  }
}

function parsePairingResult(
  payload: unknown,
  shellOrigin: string,
  requestId: string,
): BrowserPairingResult {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "pairing_request_id",
      "pairing_launch_id",
      "trusted_launch_url",
      "expires_at",
    ]) ||
    payload.schema !== "shell.browser_binding.pairing_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.pairing_request_id !== requestId ||
    typeof payload.pairing_launch_id !== "string" ||
    !CANONICAL_UUID.test(payload.pairing_launch_id) ||
    typeof payload.trusted_launch_url !== "string" ||
    !isTrustedLaunchUrl(payload.trusted_launch_url, shellOrigin) ||
    typeof payload.expires_at !== "string" ||
    !isCanonicalMicrosecondTimestamp(payload.expires_at)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return {
    pairingRequestId: requestId,
    pairingLaunchId: payload.pairing_launch_id,
    trustedLaunchUrl: payload.trusted_launch_url,
    expiresAt: payload.expires_at,
  };
}

function parseInventoryResult(
  payload: unknown,
): readonly BrowserBindingInventoryItem[] {
  if (
    !isExactRecord(payload, ["schema", "version", "bindings"]) ||
    payload.schema !== "shell.browser_binding.inventory_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    !Array.isArray(payload.bindings) ||
    payload.bindings.length > 16
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return Object.freeze(payload.bindings.map(parseInventoryItem));
}

function parseInventoryItem(value: unknown): BrowserBindingInventoryItem {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const item = value as Record<string, unknown>;
  const required = [
    "binding_id",
    "credential_schema",
    "shell_origin",
    "lifecycle_state",
    "registered_at",
  ];
  const allowed = new Set([...required, "revoked_at", "last_used_at"]);
  const keys = Object.keys(item);
  if (
    required.some((field) => !keys.includes(field)) ||
    keys.some((field) => !allowed.has(field)) ||
    typeof item.binding_id !== "string" ||
    !CANONICAL_UUID.test(item.binding_id) ||
    item.credential_schema !== BROWSER_BINDING_CREDENTIAL_SCHEMA ||
    typeof item.shell_origin !== "string" ||
    !isLoopbackShellOrigin(item.shell_origin) ||
    !["active", "revoked"].includes(String(item.lifecycle_state)) ||
    typeof item.registered_at !== "string" ||
    !isCanonicalMicrosecondTimestamp(item.registered_at) ||
    !optionalTimestamp(item.revoked_at) ||
    !optionalTimestamp(item.last_used_at) ||
    (item.lifecycle_state === "active" && item.revoked_at !== undefined) ||
    (item.lifecycle_state === "revoked" && item.revoked_at === undefined)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return {
    bindingId: item.binding_id,
    credentialSchema: BROWSER_BINDING_CREDENTIAL_SCHEMA,
    shellOrigin: item.shell_origin,
    lifecycleState: item.lifecycle_state as "active" | "revoked",
    registeredAt: item.registered_at,
    ...(item.revoked_at === undefined
      ? {}
      : { revokedAt: item.revoked_at as string }),
    ...(item.last_used_at === undefined
      ? {}
      : { lastUsedAt: item.last_used_at as string }),
  };
}

function parseRevocationResult(
  payload: unknown,
  targetBindingId: string,
  requestId: string,
  reason: BrowserBindingRevocationReason,
): BrowserBindingRevocationResult {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "revocation_request_id",
      "binding_id",
      "lifecycle_state",
      "reason_code",
      "revoked_at",
    ]) ||
    payload.schema !== "shell.browser_binding.revocation_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.revocation_request_id !== requestId ||
    payload.binding_id !== targetBindingId ||
    payload.lifecycle_state !== "revoked" ||
    payload.reason_code !== reason ||
    typeof payload.revoked_at !== "string" ||
    !isCanonicalMicrosecondTimestamp(payload.revoked_at)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return {
    revocationRequestId: requestId,
    bindingId: targetBindingId,
    reasonCode: reason,
    revokedAt: payload.revoked_at,
  };
}

interface RequestOptions extends BrowserBindingClientOptions {
  readonly headers?: Record<string, string>;
}

async function postBindingJson(
  path: string,
  body: unknown,
  successStatuses: readonly number[],
  options: RequestOptions,
): Promise<unknown> {
  const fetchImpl = options.fetchImpl ?? fetch;
  let response: Response;
  try {
    response = await fetchImpl(requestUrl(path, options.apiBase), {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...options.headers,
      },
      body: JSON.stringify(body),
      signal: options.signal,
    });
  } catch {
    throw new BrowserBindingClientError("transport_failure");
  }
  await rejectExactShellCoreOutage(response);
  requireNoStoreJson(response);
  const payload = await readStrictJson(response);
  if (!successStatuses.includes(response.status)) {
    throw parseError(payload, response.status);
  }
  return payload;
}

async function rejectExactShellCoreOutage(response: Response): Promise<void> {
  if (response.status !== 502) return;
  const cacheControl = response.headers.get("Cache-Control");
  const contentType = response.headers.get("Content-Type");
  let body: string;
  try {
    body = await response.text();
  } catch {
    throw new BrowserBindingClientError("transport_failure", response.status);
  }
  if (
    cacheControl !== null &&
    NO_STORE_DIRECTIVE.test(cacheControl) &&
    contentType === "text/plain; charset=utf-8" &&
    body === "Core is unavailable."
  ) {
    throw new BrowserBindingClientError("transport_failure", response.status);
  }
  throw new BrowserBindingClientError("protocol_failure", response.status);
}

function parseChallenge(
  payload: unknown,
  schema: string,
  requestField:
    | "registration_request_id"
    | "renewal_request_id"
    | "pairing_request_id",
  bindingId: string,
  requestId: string,
): BindingChallenge {
  const fields = [
    "schema",
    "version",
    "challenge_id",
    "binding_id",
    requestField,
    "signing_input_base64url",
    "issued_at",
    "expires_at",
  ];
  if (
    !isExactRecord(payload, fields) ||
    payload.schema !== schema ||
    payload.version !== PROTOCOL_VERSION ||
    payload.binding_id !== bindingId ||
    payload[requestField] !== requestId ||
    typeof payload.challenge_id !== "string" ||
    !CANONICAL_UUID.test(payload.challenge_id) ||
    typeof payload.signing_input_base64url !== "string" ||
    !isCanonicalBase64Url(payload.signing_input_base64url) ||
    !isOrderedMicrosecondRange(payload.issued_at, payload.expires_at, 30_000)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return {
    challengeId: payload.challenge_id,
    signingInputBase64url: payload.signing_input_base64url,
  };
}

function parseRegistrationResult(
  payload: unknown,
  pending: PendingBrowserBindingRecord,
): void {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "state",
      "binding_id",
      "registration_request_id",
      "installation_id",
      "shell_origin",
      "credential_schema",
      "registered_at",
    ]) ||
    payload.schema !== "shell.browser_binding.registration_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.state !== "active" ||
    payload.binding_id !== pending.bindingId ||
    payload.registration_request_id !== pending.registrationRequestId ||
    typeof payload.installation_id !== "string" ||
    !CANONICAL_UUID.test(payload.installation_id) ||
    payload.shell_origin !== pending.shellOrigin ||
    payload.credential_schema !== BROWSER_BINDING_CREDENTIAL_SCHEMA ||
    typeof payload.registered_at !== "string" ||
    !isCanonicalMicrosecondTimestamp(payload.registered_at)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
}

async function parseRenewalResult(
  payload: unknown,
  binding: BrowserBindingRecord,
  options: BrowserBindingSessionOptions,
): Promise<BrowserBindingRenewalResult> {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "binding_id",
      "installation_id",
      "shell_origin",
      "authority_generation",
    ]) ||
    payload.schema !== "shell.browser_binding.renewal_result.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.binding_id !== binding.bindingId ||
    typeof payload.installation_id !== "string" ||
    !CANONICAL_UUID.test(payload.installation_id) ||
    (binding.state === "active" &&
      payload.installation_id !== binding.installationId) ||
    payload.shell_origin !== binding.shellOrigin
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const generation = payload.authority_generation;
  if (
    !isExactRecord(generation, [
      "schema",
      "generation_id",
      "supervisor_lifetime_id",
      "authorization_scheme",
      "authority_token",
      "presenter_session",
    ]) ||
    generation.schema !== "shell.browser_authority_generation.v2" ||
    typeof generation.generation_id !== "string" ||
    !CANONICAL_UUID.test(generation.generation_id) ||
    typeof generation.supervisor_lifetime_id !== "string" ||
    !CANONICAL_UUID_V4.test(generation.supervisor_lifetime_id) ||
    generation.authorization_scheme !== "Bearer"
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const presenter = generation.presenter_session;
  if (
    !isExactRecord(presenter, [
      "schema",
      "presenter_session_id",
      "presenter_session_key",
      "binding_id",
      "page_instance_id",
      "shell_origin",
      "actor_id",
      "authority_scope",
      "issued_at",
      "expires_at",
    ]) ||
    presenter.schema !== "agent.run.web_shell_presenter_session.v2" ||
    typeof presenter.presenter_session_id !== "string" ||
    !CANONICAL_UUID.test(presenter.presenter_session_id) ||
    presenter.binding_id !== binding.bindingId ||
    presenter.page_instance_id !== options.pageInstanceId ||
    presenter.shell_origin !== binding.shellOrigin ||
    presenter.actor_id !== "local.node.operator" ||
    !isValidAuthorityScope(presenter.authority_scope) ||
    typeof presenter.issued_at !== "string" ||
    typeof presenter.expires_at !== "string" ||
    !isOrderedMicrosecondRange(
      presenter.issued_at,
      presenter.expires_at,
      28_800_000,
    )
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }

  let authorityToken: string | undefined;
  let presenterKeyText: string | undefined;
  try {
    authorityToken = requireOpaqueToken(generation.authority_token);
    presenterKeyText = requirePresenterKey(presenter.presenter_session_key);
    generation.authority_token = "";
    presenter.presenter_session_key = "";
    const presenterKey = await importPresenterKey(presenterKeyText);
    presenterKeyText = undefined;
    const browserBindingOperations = createBrowserBindingOperations(
      binding,
      options.pageInstanceId,
      authorityToken,
      { apiBase: options.apiBase, fetchImpl: options.fetchImpl },
    );
    let session: TrustedShellSession;
    try {
      session = createTrustedShellSession(
        authorityToken,
        {
          presenterSessionId: presenter.presenter_session_id,
          shellOrigin: binding.shellOrigin,
          actorId: "local.node.operator",
          authorityScope: presenter.authority_scope,
          issuedAt: presenter.issued_at,
          expiresAt: presenter.expires_at,
        },
        presenterKey,
        {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          runtimeGenerationId: generation.generation_id,
          supervisorLifetimeId: generation.supervisor_lifetime_id,
          browserBindingOperations: browserBindingOperations.operations,
          releaseBrowserBindingOperations: browserBindingOperations.dispose,
        },
      );
    } catch (error) {
      browserBindingOperations.dispose();
      throw error;
    }
    authorityToken = undefined;
    return {
      bindingId: binding.bindingId,
      installationId: payload.installation_id,
      session,
    };
  } finally {
    authorityToken = undefined;
    presenterKeyText = undefined;
  }
}

function parseError(payload: unknown, status: number): BrowserBindingClientError {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "code",
      "message",
      "retryable",
    ]) ||
    payload.schema !== "shell.browser_binding.error.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.retryable !== false ||
    typeof payload.code !== "string" ||
    !(payload.code in ERROR_CONTRACT)
  ) {
    return new BrowserBindingClientError("protocol_failure", status);
  }
  const code = payload.code as BrowserBindingProtocolErrorCode;
  const [expectedStatus, expectedMessage] = ERROR_CONTRACT[code];
  if (status !== expectedStatus || payload.message !== expectedMessage) {
    return new BrowserBindingClientError("protocol_failure", status);
  }
  return new BrowserBindingClientError(code, status);
}

function requireNoStoreJson(response: Response): void {
  const cacheControl = response.headers.get("Cache-Control");
  if (cacheControl === null || !NO_STORE_DIRECTIVE.test(cacheControl)) {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
  if (response.headers.get("Content-Type") !== "application/json") {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
}

async function readStrictJson(response: Response): Promise<unknown> {
  let source: string;
  try {
    source = await response.text();
  } catch {
    throw new BrowserBindingClientError("transport_failure", response.status);
  }
  if (
    source.length === 0 ||
    new TextEncoder().encode(source).byteLength > MAX_RESPONSE_BYTES
  ) {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
  try {
    assertNoDuplicateJsonKeys(source);
    return JSON.parse(source) as unknown;
  } catch {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
}

function assertNoDuplicateJsonKeys(source: string): void {
  let index = 0;
  const whitespace = () => {
    while (/\s/.test(source[index] ?? "")) index += 1;
  };
  const stringToken = (): string => {
    const start = index;
    if (source[index] !== '"') throw new Error("invalid JSON");
    index += 1;
    while (index < source.length) {
      const character = source[index];
      if (character === '"') {
        index += 1;
        return JSON.parse(source.slice(start, index)) as string;
      }
      if (character === "\\") {
        index += 1;
        if (source[index] === "u") {
          const scalar = source.slice(index + 1, index + 5);
          if (!/^[0-9a-fA-F]{4}$/.test(scalar)) throw new Error("invalid JSON");
          index += 5;
          continue;
        }
        if (!/["\\/bfnrt]/.test(source[index] ?? "")) {
          throw new Error("invalid JSON");
        }
      } else if ((character?.charCodeAt(0) ?? 0) < 0x20) {
        throw new Error("invalid JSON");
      }
      index += 1;
    }
    throw new Error("invalid JSON");
  };
  const value = () => {
    whitespace();
    if (source[index] === "{") {
      index += 1;
      whitespace();
      const names = new Set<string>();
      if (source[index] === "}") {
        index += 1;
        return;
      }
      while (true) {
        const name = stringToken();
        if (names.has(name)) throw new Error("duplicate JSON key");
        names.add(name);
        whitespace();
        if (source[index] !== ":") throw new Error("invalid JSON");
        index += 1;
        value();
        whitespace();
        if (source[index] === "}") {
          index += 1;
          return;
        }
        if (source[index] !== ",") throw new Error("invalid JSON");
        index += 1;
        whitespace();
      }
    }
    if (source[index] === "[") {
      index += 1;
      whitespace();
      if (source[index] === "]") {
        index += 1;
        return;
      }
      while (true) {
        value();
        whitespace();
        if (source[index] === "]") {
          index += 1;
          return;
        }
        if (source[index] !== ",") throw new Error("invalid JSON");
        index += 1;
      }
    }
    if (source[index] === '"') {
      stringToken();
      return;
    }
    const remainder = source.slice(index);
    const token = remainder.match(
      /^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/,
    )?.[0];
    if (token === undefined) throw new Error("invalid JSON");
    index += token.length;
  };
  value();
  whitespace();
  if (index !== source.length) throw new Error("invalid JSON");
}

function isOrderedMicrosecondRange(
  issued: unknown,
  expires: unknown,
  expectedMilliseconds: number,
): boolean {
  if (
    typeof issued !== "string" ||
    typeof expires !== "string" ||
    !isCanonicalMicrosecondTimestamp(issued) ||
    !isCanonicalMicrosecondTimestamp(expires)
  ) {
    return false;
  }
  return Date.parse(expires) - Date.parse(issued) === expectedMilliseconds;
}

function isCanonicalMicrosecondTimestamp(value: string): boolean {
  if (!CANONICAL_MICROSECOND_TIMESTAMP.test(value)) return false;
  const epoch = Date.parse(value);
  return (
    Number.isFinite(epoch) &&
    new Date(epoch).toISOString() === `${value.slice(0, 23)}Z`
  );
}

function optionalTimestamp(value: unknown): boolean {
  return (
    value === undefined ||
    (typeof value === "string" && isCanonicalMicrosecondTimestamp(value))
  );
}

function isLoopbackShellOrigin(value: string): boolean {
  try {
    const parsed = new URL(value);
    return (
      parsed.protocol === "http:" &&
      parsed.hostname === "127.0.0.1" &&
      parsed.port !== "" &&
      parsed.pathname === "/" &&
      parsed.search === "" &&
      parsed.hash === "" &&
      parsed.origin === value
    );
  } catch {
    return false;
  }
}

function isTrustedLaunchUrl(value: string, shellOrigin: string): boolean {
  try {
    const parsed = new URL(value);
    const fragment = parsed.hash.slice(1).split("&");
    if (
      parsed.origin !== shellOrigin ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      fragment.length !== 2
    ) {
      return false;
    }
    const handoffs = new Map<string, string>();
    for (const field of fragment) {
      const [name, code, trailing] = field.split("=");
      if (
        trailing !== undefined ||
        handoffs.has(name) ||
        ![
          "branespace_handoff",
          "branespace_presenter_handoff",
        ].includes(name) ||
        !/^[A-Za-z0-9_-]{43}$/.test(code ?? "")
      ) {
        return false;
      }
      handoffs.set(name, code);
    }
    return (
      handoffs.size === 2 &&
      handoffs.get("branespace_handoff") !==
        handoffs.get("branespace_presenter_handoff")
    );
  } catch {
    return false;
  }
}

function isValidAuthorityScope(value: unknown): value is string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    value.includes("\0") ||
    new TextEncoder().encode(value).byteLength > 8_192
  ) {
    return false;
  }
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return false;
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return false;
    }
  }
  return true;
}

async function importPresenterKey(value: string): Promise<CryptoKey> {
  const match = HMAC_SHA256.exec(value);
  if (match === null) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const bytes = Uint8Array.from(match[1].match(/../g) ?? [], (pair) =>
    Number.parseInt(pair, 16),
  );
  try {
    const key = await crypto.subtle.importKey(
      "raw",
      bytes,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    requireSigningKey(key, "HMAC");
    return key;
  } finally {
    bytes.fill(0);
  }
}

function requirePresenterKey(value: unknown): string {
  if (typeof value !== "string" || !HMAC_SHA256.test(value)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

function requireSigningKey(key: CryptoKey, name: "ECDSA" | "HMAC"): void {
  if (
    typeof key !== "object" ||
    key === null ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign"
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  if (name === "ECDSA") {
    const algorithm = key.algorithm as EcKeyAlgorithm;
    if (
      key.type !== "private" ||
      algorithm.name !== "ECDSA" ||
      algorithm.namedCurve !== "P-256"
    ) {
      throw new BrowserBindingClientError("protocol_failure");
    }
  } else {
    const algorithm = key.algorithm as HmacKeyAlgorithm;
    if (
      key.type !== "secret" ||
      algorithm.name !== "HMAC" ||
      algorithm.hash.name !== "SHA-256"
    ) {
      throw new BrowserBindingClientError("protocol_failure");
    }
  }
}

function requireOpaqueToken(value: unknown): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    /\s/.test(value)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

function requireUuid(value: string): string {
  if (!CANONICAL_UUID.test(value)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

function isCanonicalBase64Url(value: string): boolean {
  if (!CANONICAL_BASE64URL.test(value) || value.includes("=")) return false;
  try {
    const bytes = decodeCanonicalBase64Url(value);
    return encodeBase64Url(bytes) === value;
  } catch {
    return false;
  }
}

function decodeCanonicalBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const remainder = value.length % 4;
  if (remainder === 1) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  let decoded: string;
  try {
    decoded = atob(
      value.replace(/-/g, "+").replace(/_/g, "/") +
        (remainder === 0 ? "" : "=".repeat(4 - remainder)),
    );
  } catch {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const bytes = new Uint8Array(new ArrayBuffer(decoded.length));
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  if (encodeBase64Url(bytes) !== value) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return bytes;
}

function encodeBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function lowercaseHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

function isExactRecord(
  value: unknown,
  fields: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const keys = Object.keys(value);
  return (
    keys.length === fields.length && fields.every((field) => keys.includes(field))
  );
}

function requestUrl(path: string, apiBase = ""): string {
  return `${apiBase.trim().replace(/\/+$/, "")}${path}`;
}
