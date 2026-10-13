import { isCanonicalBase64Url32, type CapturedStorageSetupFragment } from "../../bootstrap/launchFragment";
import { postJson } from "../transport/apiClient";

const OPERATIONS = ["inspect", "prepare", "test-connection", "create", "reconcile", "cleanup", "abandon", "maintain", "continue"] as const;
export type StorageSetupOperation = typeof OPERATIONS[number];

/** Setup-only transport. It never exposes or persists its native authority. */
export interface StorageSetupAuthority {
  readonly generationId: string;
  readonly expiresAt: string;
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
  let generationId: string;
  let expiresAt: string;
  let expiry: number;
  try {
    const value = await postJson<Record<string, unknown>>("/api/v1/storage-setup/authority-handoff", {
      body: { handoff_code: handoff }, fetchImpl, maxResponseBytes: 4096,
      acceptedStatuses: [200], signal: AbortSignal.timeout(10_000),
    });
    handoff = undefined;
    if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).sort().join() !== "authority_token,expires_at,generation_id,schema,scheme" ||
      value.schema !== "branespace.storage_setup.authority.v1" || value.scheme !== "Bearer" ||
      typeof value.authority_token !== "string" || !isCanonicalBase64Url32(value.authority_token) ||
      typeof value.generation_id !== "string" || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value.generation_id) ||
      typeof value.expires_at !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(value.expires_at)) {
      throw new StorageSetupUnavailable();
    }
    expiry = Date.parse(value.expires_at);
    if (!Number.isFinite(expiry) || new Date(expiry).toISOString().replace(".000Z", "Z") !== value.expires_at ||
      expiry <= now() || expiry > now() + 30 * 60_000) throw new StorageSetupUnavailable();
    authority = value.authority_token; value.authority_token = "";
    generationId = value.generation_id; expiresAt = value.expires_at;
  } catch {
    authority = undefined;
    throw new StorageSetupUnavailable();
  } finally { handoff = undefined; }

  return Object.freeze({
    generationId, expiresAt,
    dispose() { authority = undefined; },
    async request(operation: StorageSetupOperation, body: unknown) {
      if (!OPERATIONS.includes(operation) || !authority || now() >= expiry) {
        authority = undefined; throw new StorageSetupUnavailable();
      }
      try {
        return await postJson(`/api/v1/storage-setup/${operation}`, {
          body, headers: { Authorization: `Bearer ${authority}` }, fetchImpl,
          maxResponseBytes: 65_536, acceptedStatuses: [200], signal: AbortSignal.timeout(30_000),
        });
      } catch {
        // Native work may outlive this request. Only later authenticated
        // inspection/reconciliation may establish its result; never replay.
        throw new StorageSetupUnavailable(operation !== "inspect");
      }
    },
  });
}
