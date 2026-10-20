import { isCanonicalBase64Url32 } from "../../../bootstrap/launchFragment";
import type {
  ShellSessionReattachmentMaterialResponse,
  ShellSessionReattachmentProof,
  ShellSessionReattachmentResultResponse,
  ShellAuthorityHandoffResponse,
  WebShellPresenterSessionResponse,
} from "../../../contracts/governance/authority/shellAuthority";

const NO_STORE_DIRECTIVE = /(?:^|,)\s*no-store\s*(?:,|$)/i;
const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CANONICAL_TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;
const PRESENTER_SESSION_SCHEMA_ID = "agent.run.web_shell_presenter_session.v1";

interface RedemptionOptions {
  apiBase?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

export async function redeemShellAuthorityHandoff(
  handoffCode: string,
  options: RedemptionOptions = {},
): Promise<ShellAuthorityHandoffResponse> {
  const { payload } = await postBootstrapJson(
    "/api/v1/shell/authority-handoff",
    { handoff_code: handoffCode },
    200,
    options,
  );
  return parseShellAuthorityHandoffResponse(payload);
}

export async function redeemWebShellPresenterHandoff(
  handoffCode: string,
  authorityToken: string,
  shellOrigin: string,
  options: RedemptionOptions = {},
): Promise<WebShellPresenterSessionResponse> {
  const { payload } = await postBootstrapJson(
    "/api/v1/shell/presenter-sessions",
    {
      schema_id: "agent.run.web_shell_presenter_bootstrap.v1",
      schema_version: 1,
      handoff_code: handoffCode,
    },
    201,
    {
      ...options,
      headers: {
        Authorization: `Bearer ${requireOpaqueHeaderToken(authorityToken)}`,
      },
    },
  );
  return parseWebShellPresenterSession(payload, shellOrigin);
}

export async function registerShellSessionReattachment(
  presenterSessionId: string,
  authorityToken: string,
  shellOrigin: string,
  options: RedemptionOptions = {},
): Promise<ShellSessionReattachmentMaterialResponse> {
  const { payload } = await postBootstrapJson(
    "/api/v1/shell/session-reattachments",
    {
      schema_id: "shell.session_reattachment_registration.v1",
      schema_version: 1,
      presenter_session_id: requireCanonicalUuid(presenterSessionId),
    },
    201,
    {
      ...options,
      headers: {
        Authorization: `Bearer ${requireOpaqueHeaderToken(authorityToken)}`,
      },
    },
  );
  return parseShellSessionReattachmentMaterial(payload, shellOrigin);
}

export async function redeemShellSessionReattachment(
  proof: ShellSessionReattachmentProof,
  shellOrigin: string,
  options: RedemptionOptions = {},
): Promise<ShellSessionReattachmentResultResponse> {
  const { payload } = await postBootstrapJson(
    "/api/v1/shell/session-reattachments/proofs",
    proof,
    200,
    options,
  );
  return parseShellSessionReattachmentResult(payload, shellOrigin);
}

interface BootstrapRequestOptions extends RedemptionOptions {
  headers?: Record<string, string>;
}

async function postBootstrapJson(
  path: string,
  body: unknown,
  expectedStatus: 200 | 201,
  options: BootstrapRequestOptions,
): Promise<{ payload: unknown; response: Response }> {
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
    throw new Error("Unable to bootstrap the trusted Web Shell.");
  }
  if (response.status !== expectedStatus) {
    throw new Error("Trusted Web Shell bootstrap was rejected.");
  }
  requireNoStore(response);
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new Error("Trusted Web Shell bootstrap returned invalid JSON.");
  }
  return { payload, response };
}

function parseShellAuthorityHandoffResponse(
  payload: unknown,
): ShellAuthorityHandoffResponse {
  if (!isExactRecord(payload, ["authorization_scheme", "authority_token"])) {
    throw new Error("Shell authority handoff response is invalid.");
  }
  if (payload.authorization_scheme !== "Bearer") {
    throw new Error("Shell authority handoff response scheme is invalid.");
  }
  return {
    authorizationScheme: "Bearer",
    authorityToken: requireOpaqueHeaderToken(payload.authority_token),
  };
}

export function parseWebShellPresenterSession(
  payload: unknown,
  expectedOrigin: string,
): WebShellPresenterSessionResponse {
  const fields = [
    "schema_id",
    "schema_version",
    "presenter_session_id",
    "presenter_session_key",
    "shell_origin",
    "actor_id",
    "authority_scope",
    "issued_at",
    "expires_at",
  ] as const;
  if (!isExactRecord(payload, fields)) {
    throw new Error("Web Shell presenter session response is invalid.");
  }
  if (
    payload.schema_id !== PRESENTER_SESSION_SCHEMA_ID ||
    payload.schema_version !== 1 ||
    typeof payload.presenter_session_id !== "string" ||
    !CANONICAL_UUID.test(payload.presenter_session_id) ||
    typeof payload.presenter_session_key !== "string" ||
    !isCanonicalBase64Url32(payload.presenter_session_key) ||
    payload.shell_origin !== expectedOrigin ||
    payload.actor_id !== "local.node.operator" ||
    !isValidAuthorityScope(payload.authority_scope) ||
    typeof payload.issued_at !== "string" ||
    typeof payload.expires_at !== "string" ||
    !isCanonicalUtcSeconds(payload.issued_at) ||
    !isCanonicalUtcSeconds(payload.expires_at)
  ) {
    throw new Error("Web Shell presenter session response is invalid.");
  }
  const issuedAt = Date.parse(payload.issued_at);
  const expiresAt = Date.parse(payload.expires_at);
  if (expiresAt - issuedAt !== 28_800_000) {
    throw new Error("Web Shell presenter session lifetime is invalid.");
  }
  return {
    schemaId: PRESENTER_SESSION_SCHEMA_ID,
    schemaVersion: 1,
    presenterSessionId: payload.presenter_session_id,
    presenterSessionKey: payload.presenter_session_key,
    shellOrigin: payload.shell_origin,
    actorId: "local.node.operator",
    authorityScope: payload.authority_scope,
    issuedAt: payload.issued_at,
    expiresAt: payload.expires_at,
  };
}

function parseShellSessionReattachmentMaterial(
  payload: unknown,
  expectedOrigin: string,
): ShellSessionReattachmentMaterialResponse {
  const fields = [
    "schema_id",
    "schema_version",
    "reattachment_id",
    "reattachment_key",
    "shell_origin",
    "issued_at",
    "expires_at",
  ] as const;
  if (!isExactRecord(payload, fields)) {
    throw new Error("Shell reattachment material is invalid.");
  }
  if (
    payload.schema_id !== "shell.session_reattachment.v1" ||
    payload.schema_version !== 1 ||
    typeof payload.reattachment_id !== "string" ||
    !CANONICAL_UUID.test(payload.reattachment_id) ||
    typeof payload.reattachment_key !== "string" ||
    !isCanonicalBase64Url32(payload.reattachment_key) ||
    payload.shell_origin !== expectedOrigin ||
    typeof payload.issued_at !== "string" ||
    typeof payload.expires_at !== "string" ||
    !isCanonicalUtcSeconds(payload.issued_at) ||
    !isCanonicalUtcSeconds(payload.expires_at) ||
    Date.parse(payload.expires_at) <= Date.parse(payload.issued_at)
  ) {
    throw new Error("Shell reattachment material is invalid.");
  }
  return {
    schemaId: "shell.session_reattachment.v1",
    schemaVersion: 1,
    reattachmentId: payload.reattachment_id,
    reattachmentKey: payload.reattachment_key,
    shellOrigin: expectedOrigin,
    issuedAt: payload.issued_at,
    expiresAt: payload.expires_at,
  };
}

function parseShellSessionReattachmentResult(
  payload: unknown,
  expectedOrigin: string,
): ShellSessionReattachmentResultResponse {
  const fields = [
    "schema_id",
    "schema_version",
    "authorization_scheme",
    "authority_token",
    "presenter_session",
    "reattachment",
  ] as const;
  if (
    !isExactRecord(payload, fields) ||
    payload.schema_id !== "shell.session_reattachment_result.v1" ||
    payload.schema_version !== 1 ||
    payload.authorization_scheme !== "Bearer"
  ) {
    throw new Error("Shell reattachment result is invalid.");
  }
  const authorityToken = requireOpaqueHeaderToken(payload.authority_token);
  const presenterSession = parseWebShellPresenterSession(
    payload.presenter_session,
    expectedOrigin,
  );
  const reattachment = parseShellSessionReattachmentMaterial(
    payload.reattachment,
    expectedOrigin,
  );
  if (
    presenterSession.issuedAt !== reattachment.issuedAt ||
    presenterSession.expiresAt !== reattachment.expiresAt
  ) {
    throw new Error("Shell reattachment result is invalid.");
  }
  return {
    schemaId: "shell.session_reattachment_result.v1",
    schemaVersion: 1,
    authorizationScheme: "Bearer",
    authorityToken,
    presenterSession,
    reattachment,
  };
}

function isCanonicalUtcSeconds(value: string): boolean {
  if (!CANONICAL_TIMESTAMP.test(value)) {
    return false;
  }
  const epoch = Date.parse(value);
  return (
    Number.isFinite(epoch) &&
    new Date(epoch).toISOString().replace(".000Z", "Z") === value
  );
}

function requireNoStore(response: Response): void {
  const cacheControl = response.headers.get("Cache-Control");
  if (cacheControl === null || !NO_STORE_DIRECTIVE.test(cacheControl)) {
    throw new Error("Trusted Web Shell bootstrap response was cacheable.");
  }
}

function requireOpaqueHeaderToken(value: unknown): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    /\s/.test(value)
  ) {
    throw new Error("Trusted Web Shell authority token is invalid.");
  }
  return value;
}

function requireCanonicalUuid(value: unknown): string {
  if (typeof value !== "string" || !CANONICAL_UUID.test(value)) {
    throw new Error("Trusted Web Shell session id is invalid.");
  }
  return value;
}

function isValidAuthorityScope(value: unknown): value is string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    value.includes("\0") ||
    !hasOnlyUnicodeScalars(value)
  ) {
    return false;
  }
  return new TextEncoder().encode(value).byteLength <= 8_192;
}

function hasOnlyUnicodeScalars(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const codeUnit = value.charCodeAt(index);
    if (codeUnit >= 0xd800 && codeUnit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        return false;
      }
      index += 1;
    } else if (codeUnit >= 0xdc00 && codeUnit <= 0xdfff) {
      return false;
    }
  }
  return true;
}

function isExactRecord(
  value: unknown,
  fields: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const keys = Object.keys(value);
  return keys.length === fields.length && fields.every((field) => keys.includes(field));
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${path}`;
}
