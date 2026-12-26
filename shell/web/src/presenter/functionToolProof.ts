import type { ToolRememberScope } from "../contracts/functionTools/functionToolRuns";
import type { WebShellPresenterSessionMetadata } from "../contracts/governance/authority/shellAuthority";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "./canonicalJson";
import { presenterTimestampForComparison } from "./presenterTimestamp";

export const TOOL_SESSION_SCHEMA =
  "agent.run.web_shell_tool_operation_session.v1";
export const TOOL_KEY_PROTOCOL =
  "agent.run.web_shell_tool_operation_session_key.v1";
export const TOOL_PROOF_SCHEMA =
  "agent.run.web_shell_tool_operation_presenter_proof.v1";
export const TOOL_REMEMBER_PROOF_SCHEMA =
  "agent.run.web_shell_tool_operation_presenter_proof.v2";

/** Public, exact Core descriptor. It contains no signing material. */
export interface ToolPresenterDescriptor {
  readonly schema_id: typeof TOOL_SESSION_SCHEMA;
  readonly schema_version: 1;
  readonly job_id: string;
  readonly parent_presenter_session_id: string;
  readonly host_generation_id: string;
  readonly presenter_session_id: string;
  readonly shell_origin: string;
  readonly actor_id: "local.node.operator";
  readonly authority_scope: string;
  readonly issued_at: string;
  readonly expires_at: string;
}

export interface UnsignedToolOperationProof {
  readonly schema_id: typeof TOOL_PROOF_SCHEMA | typeof TOOL_REMEMBER_PROOF_SCHEMA;
  readonly remember_scope?: ToolRememberScope;
  readonly schema_version: 1;
  readonly target_kind: "tool_operation";
  readonly presenter_session_id: string;
  readonly approval_id: string;
  readonly challenge_id: string;
  readonly decision: "approve" | "deny";
  readonly canonical_request_digest: string;
  readonly trusted_rendering_digest: string;
  readonly fingerprint: string;
  readonly actor_id: "local.node.operator";
  readonly authority_scope: string;
  readonly shell_origin: string;
  readonly issued_at: string;
  readonly expires_at: string;
  readonly presenter_nonce: string;
}

export interface ToolOperationProof extends UnsignedToolOperationProof {
  readonly mac: string;
}

const DESCRIPTOR_FIELDS = [
  "actor_id",
  "authority_scope",
  "expires_at",
  "host_generation_id",
  "issued_at",
  "job_id",
  "parent_presenter_session_id",
  "presenter_session_id",
  "schema_id",
  "schema_version",
  "shell_origin",
] as const;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function parseToolPresenterDescriptor(
  value: unknown,
  parent: WebShellPresenterSessionMetadata,
  hostGenerationId: string,
  jobId: string,
): ToolPresenterDescriptor {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw unavailable();
  }
  const record = value as Record<string, unknown>;
  if (
    Object.keys(record).sort().join("\0") !== DESCRIPTOR_FIELDS.join("\0") ||
    record.schema_id !== TOOL_SESSION_SCHEMA ||
    record.schema_version !== 1 ||
    record.job_id !== jobId ||
    record.host_generation_id !== hostGenerationId ||
    record.parent_presenter_session_id !== parent.presenterSessionId ||
    record.presenter_session_id === parent.presenterSessionId ||
    record.actor_id !== parent.actorId ||
    record.authority_scope !== parent.authorityScope ||
    record.shell_origin !== parent.shellOrigin ||
    [
      "job_id",
      "host_generation_id",
      "parent_presenter_session_id",
      "presenter_session_id",
    ].some(
      (name) =>
        typeof record[name] !== "string" || !UUID.test(record[name] as string),
    ) ||
    canonicalJsonV1Bytes(record as CanonicalJsonValue).byteLength > 16_384
  ) {
    throw unavailable();
  }
  const issued = timestamp(record.issued_at);
  const expires = timestamp(record.expires_at);
  const now = Date.now();
  if (
    presenterTimestampForComparison(record.issued_at as string) < presenterTimestampForComparison(parent.issuedAt) ||
    issued > now ||
    expires <= now ||
    expires <= issued ||
    presenterTimestampForComparison(record.expires_at as string) > presenterTimestampForComparison(parent.expiresAt)
  ) {
    throw unavailable();
  }
  return Object.freeze({ ...record }) as unknown as ToolPresenterDescriptor;
}

/** Called only inside trusted authority custody; the returned key stays there. */
export async function deriveToolPresenterKey(
  descriptor: ToolPresenterDescriptor,
  parentKey: CryptoKey,
): Promise<CryptoKey> {
  const info = domainBytes(TOOL_KEY_PROTOCOL, descriptor);
  const preimage = new Uint8Array(info.byteLength + 1);
  preimage.set(info);
  preimage[info.byteLength] = 1;
  const derived = new Uint8Array(
    await crypto.subtle.sign("HMAC", parentKey, preimage),
  );
  try {
    return await crypto.subtle.importKey(
      "raw",
      derived,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
  } finally {
    derived.fill(0);
  }
}

export async function signToolOperationProof(
  unsigned: UnsignedToolOperationProof,
  key: CryptoKey,
): Promise<ToolOperationProof> {
  const signature = await crypto.subtle.sign(
    "HMAC",
    key,
    domainBytes(unsigned.schema_id, unsigned),
  );
  const hex = Array.from(new Uint8Array(signature), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
  return { ...unsigned, mac: `hmac-sha256:${hex}` };
}

function domainBytes(protocol: string, value: object): Uint8Array<ArrayBuffer> {
  const domain = new TextEncoder().encode(protocol + "\0");
  const canonical = canonicalJsonV1Bytes(value as CanonicalJsonValue);
  const bytes = new Uint8Array(domain.byteLength + canonical.byteLength);
  bytes.set(domain);
  bytes.set(canonical, domain.byteLength);
  return bytes;
}

function timestamp(value: unknown): number {
  if (
    typeof value !== "string" ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(value)
  ) {
    throw unavailable();
  }
  const parsed = Date.parse(value);
  if (
    !Number.isFinite(parsed) ||
    new Date(parsed).toISOString() !== value.replace("Z", ".000Z")
  ) {
    throw unavailable();
  }
  return parsed;
}

function unavailable(): Error {
  return new Error("Tool approval presenter is unavailable.");
}
