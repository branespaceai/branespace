import { isCanonicalBase64Url32, type CapturedStorageSetupFragment } from "../../bootstrap/launchFragment";
import { postJson } from "../transport/apiClient";

const OPERATIONS = ["inspect", "prepare", "test-connection", "create", "reconcile", "cleanup", "abandon", "maintain", "continue"] as const;
const MAX_AUTHORITY_LIFETIME_MS = 15 * 60_000;
export type StorageSetupOperation = typeof OPERATIONS[number];

/** Setup-only transport. It never exposes or persists its native authority. */
export interface StorageSetupAuthority {
  readonly generationId: string;
  readonly expiresAt: string;
  readonly renewalExpiresAt: string;
  canRenew(): boolean;
  renew(): Promise<void>;
  expire(): void;
  request(operation: StorageSetupOperation, body: unknown): Promise<unknown>;
  dispose(): void;
}

export class StorageSetupUnavailable extends Error {
  constructor(readonly uncertain = false) {
    super(uncertain ? "The setup result is unconfirmed. Inspect its status before continuing." : "Open database setup again from Branespace on this computer.");
    this.name = "StorageSetupUnavailable";
  }
}

interface SetupAuthorityOptions {
  readonly fetchImpl?: typeof fetch;
  readonly now?: () => number;
}

/** One exchange, with no stored-binding fallback or retry after a lost reply. */
export async function redeemStorageSetupAuthority(
  launch: CapturedStorageSetupFragment,
  options: SetupAuthorityOptions = {},
): Promise<StorageSetupAuthority> {
  if (launch.state !== "captured") throw new StorageSetupUnavailable();
  let handoff = launch.consume();
  if (!handoff || !isCanonicalBase64Url32(handoff)) throw new StorageSetupUnavailable();
  const now = options.now ?? Date.now;
  const fetchImpl: typeof fetch = async (input, init) => {
    const response = await (options.fetchImpl ?? fetch)(input, { ...init, redirect: "error" });
    if (!/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get("cache-control") ?? "")) {
      await response.body?.cancel();
      throw new StorageSetupUnavailable();
    }
    return response;
  };
  let authority: string | undefined;
  let renewal: string | undefined;
  let generationId: string;
  let expiresAt: string;
  let renewalExpiresAt: string;
  let expiry: number;
  let renewalExpiry: number;
  let disposed = false;
  const inspectionLifetime = new AbortController();

  function timestamp(value: unknown): number {
    if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(value)) throw new StorageSetupUnavailable();
    const parsed = Date.parse(value);
    if (!Number.isFinite(parsed) || new Date(parsed).toISOString().replace(".000Z", "Z") !== value) throw new StorageSetupUnavailable();
    return parsed;
  }
  function accept(value: Record<string, unknown>, previousRenewal?: string, previousAuthority?: string): void {
    try {
      if (!value || typeof value !== "object" || Array.isArray(value) ||
        Object.keys(value).sort().join() !== "authority_token,expires_at,generation_id,renewal_expires_at,renewal_token,schema,scheme" ||
        value.schema !== "branespace.storage_setup.authority.v2" || value.scheme !== "Bearer" ||
        typeof value.authority_token !== "string" || !isCanonicalBase64Url32(value.authority_token) ||
        typeof value.renewal_token !== "string" || !isCanonicalBase64Url32(value.renewal_token) ||
        value.authority_token === value.renewal_token || value.renewal_token === previousRenewal || value.authority_token === previousAuthority ||
        typeof value.generation_id !== "string" || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value.generation_id)) throw new StorageSetupUnavailable();
      const nextExpiry = timestamp(value.expires_at);
      const nextRenewalExpiry = timestamp(value.renewal_expires_at);
      const currentTime = now();
      if (nextExpiry <= currentTime || nextExpiry > currentTime + MAX_AUTHORITY_LIFETIME_MS || nextExpiry > nextRenewalExpiry ||
        nextRenewalExpiry <= currentTime || nextRenewalExpiry > currentTime + 4 * 60 * 60_000 ||
        (previousRenewal && (value.generation_id !== generationId || value.renewal_expires_at !== renewalExpiresAt))) throw new StorageSetupUnavailable();
      if (disposed) throw new StorageSetupUnavailable();
      authority = value.authority_token; renewal = value.renewal_token;
      generationId = value.generation_id; expiresAt = value.expires_at as string;
      renewalExpiresAt = value.renewal_expires_at as string; expiry = nextExpiry; renewalExpiry = nextRenewalExpiry;
    } finally {
      if (value && typeof value === "object") { value.authority_token = ""; value.renewal_token = ""; }
    }
  }
  try {
    const value = await postJson<Record<string, unknown>>("/api/v1/storage-setup/authority-handoff", {
      body: { handoff_code: handoff }, fetchImpl, maxResponseBytes: 4096,
      acceptedStatuses: [200], signal: AbortSignal.timeout(10_000),
    });
    handoff = undefined;
    accept(value);
  } catch {
    authority = undefined; renewal = undefined;
    throw new StorageSetupUnavailable();
  } finally { handoff = undefined; }

  const canRenew = () => !disposed && !!renewal && now() < renewalExpiry;
  return Object.freeze({
    get generationId() { return generationId; },
    get expiresAt() { return expiresAt; },
    get renewalExpiresAt() { return renewalExpiresAt; },
    canRenew,
    expire() { authority = undefined; },
    dispose() { disposed = true; authority = undefined; renewal = undefined; inspectionLifetime.abort(); },
    async renew() {
      if (!canRenew()) { renewal = undefined; throw new StorageSetupUnavailable(); }
      let priorRenewal = renewal;
      const priorAuthority = authority;
      // Consume local custody before dispatch. A lost reply cannot replay renewal.
      authority = undefined; renewal = undefined;
      try {
        const value = await postJson<Record<string, unknown>>("/api/v1/storage-setup/authority-renew", {
          body: {}, headers: { Authorization: `Bearer ${priorRenewal}` }, fetchImpl,
          maxResponseBytes: 4096, acceptedStatuses: [200], signal: AbortSignal.timeout(10_000),
        });
        accept(value, priorRenewal, priorAuthority);
      } catch {
        authority = undefined; renewal = undefined;
        throw new StorageSetupUnavailable();
      } finally { priorRenewal = undefined; }
    },
    async request(operation: StorageSetupOperation, body: unknown) {
      const remaining = expiry - now();
      if (!OPERATIONS.includes(operation) || !authority || remaining <= 0) {
        authority = undefined; throw new StorageSetupUnavailable();
      }
      try {
        // A cold catalog inspection verifies the installed Core files before it can reply.
        const signal = operation === "inspect"
          ? AbortSignal.any([inspectionLifetime.signal, AbortSignal.timeout(Math.min(remaining, MAX_AUTHORITY_LIFETIME_MS))])
          : AbortSignal.timeout(30_000);
        return await postJson(`/api/v1/storage-setup/${operation}`, {
          body, headers: { Authorization: `Bearer ${authority}`, Accept: 'application/json; profile="branespace.storage-setup.diagnostics.v2"' }, fetchImpl,
          maxResponseBytes: 65_536, acceptedStatuses: [200], signal,
        });
      } catch {
        // Native work may outlive this request. Only later authenticated
        // inspection/reconciliation may establish its result; never replay.
        throw new StorageSetupUnavailable(operation !== "inspect");
      }
    },
  });
}
