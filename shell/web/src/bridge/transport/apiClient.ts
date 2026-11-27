export type ApiClientErrorKind =
  | "http"
  | "invalid_json"
  | "invalid_request"
  | "network"
  | "aborted"
  | "response_too_large";

const DEFAULT_MAX_RESPONSE_BYTES = 4_194_304;

/** Keep a read deadline distinguishable from replacement or disposal. */
export function startRequestDeadline(controller: AbortController, milliseconds: number): () => void {
  const timer = setTimeout(() => controller.abort(
    new DOMException("The local request timed out. Try again.", "TimeoutError"),
  ), milliseconds);
  const clear = () => clearTimeout(timer);
  controller.signal.addEventListener("abort", clear, { once: true });
  return () => { clear(); controller.signal.removeEventListener("abort", clear); };
}

export class ApiClientError extends Error {
  readonly kind: ApiClientErrorKind;
  readonly status: number | undefined;

  constructor(message: string, kind: ApiClientErrorKind, status?: number, readonly detailCode?: string) {
    super(message);
    this.name = "ApiClientError";
    this.kind = kind;
    this.status = status;
  }
}

export interface JsonRequestOptions {
  apiBase?: string;
  fetchImpl?: typeof fetch;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  acceptedStatuses?: readonly number[];
  maxResponseBytes?: number;
  errorDetails?: Readonly<Record<number, readonly string[]>>;
}

export interface JsonPostRequestOptions extends JsonRequestOptions {
  body: unknown;
  redirect?: "error";
  headers?: Record<string, string>;
}

export interface BinaryPostRequestOptions extends JsonRequestOptions {
  body: Blob;
  contentType: string;
}

export type BinaryGetRequestOptions = JsonRequestOptions;

export interface TextEventStreamEvent {
  readonly event: string;
  readonly data: string;
  readonly id: string | null;
}

export interface TextEventStreamOptions extends JsonRequestOptions {
  onEvent(event: TextEventStreamEvent): void;
  maxEventBytes?: number;
}

export type JsonPutRequestOptions = JsonPostRequestOptions;
export type JsonPatchRequestOptions = JsonPostRequestOptions;

export async function fetchJson<T>(
  path: string,
  options: JsonRequestOptions = {},
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }

  return parseJsonResponse<T>(response, options);
}

export async function fetchBinary(
  path: string,
  options: BinaryGetRequestOptions = {},
): Promise<Blob> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;
  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "*/*",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }
  return parseBinaryResponse(response, options);
}

/** Origin-bound local reads use POST because browsers omit Origin on same-origin GET. */
export async function postJsonBinary(
  path: string,
  options: JsonPostRequestOptions,
): Promise<Blob> {
  let response: Response;
  try {
    response = await (options.fetchImpl ?? fetch)(requestUrl(path, options.apiBase), {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: { Accept: "*/*", "Content-Type": "application/json", ...options.headers },
      body: JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }
  return parseBinaryResponse(response, options);
}

async function parseBinaryResponse(response: Response, options: JsonRequestOptions): Promise<Blob> {
  if (!response.ok && !(options.acceptedStatuses ?? []).includes(response.status)) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
      await allowedErrorDetail(response, options.errorDetails?.[response.status]),
    );
  }
  const maximum = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
  if (!Number.isInteger(maximum) || maximum < 1) {
    throw new TypeError("Binary response bound is invalid.");
  }
  const declaredLength = response.headers.get("Content-Length");
  if (
    declaredLength !== null &&
    /^[0-9]+$/.test(declaredLength) &&
    Number(declaredLength) > maximum
  ) {
    void response.body?.cancel().catch(() => undefined);
    throw new ApiClientError(
      "The local branespace node returned an oversized response.",
      "response_too_large",
      response.status,
    );
  }
  const reader = response.body?.getReader();
  const chunks: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    if (reader) while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maximum) throw new ApiClientError(
        "The local branespace node returned an oversized response.", "response_too_large", response.status,
      );
      chunks.push(new Uint8Array(value));
    }
  } catch (error) {
    if (error instanceof ApiClientError) throw error;
    throw requestFailure(options.signal);
  } finally { if (reader) { void reader.cancel().catch(() => undefined); reader.releaseLock(); } }
  const contentType = response.headers.get("Content-Type")?.split(";", 1)[0] ?? "";
  return new Blob(chunks, { type: contentType });
}

export async function postJson<T>(
  path: string,
  options: JsonPostRequestOptions,
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      method: "POST",
      ...(options.redirect ? { redirect: options.redirect } : {}),
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...options.headers,
      },
      body: JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }

  return parseJsonResponse<T>(response, options);
}

export async function putJson<T>(
  path: string,
  options: JsonPutRequestOptions,
): Promise<T> {
  return sendJson<T>("PUT", path, options);
}

export async function patchJson<T>(
  path: string,
  options: JsonPatchRequestOptions,
): Promise<T> {
  return sendJson<T>("PATCH", path, options);
}

export async function deleteJson<T>(
  path: string,
  options: JsonPostRequestOptions,
): Promise<T> {
  return sendJson<T>("DELETE", path, options);
}

export async function postJsonWithoutBody<T>(
  path: string,
  options: JsonRequestOptions = {},
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }

  return parseJsonResponse<T>(response, options);
}

export async function postBinaryJson<T>(
  path: string,
  options: BinaryPostRequestOptions,
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        "Content-Type": options.contentType,
        ...options.headers,
      },
      body: options.body,
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }

  return parseJsonResponse<T>(response, options);
}

export async function fetchTextEventStream(
  path: string,
  options: TextEventStreamOptions,
): Promise<void> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;
  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "text/event-stream",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }
  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }
  if (!(response.headers.get("Content-Type") ?? "").startsWith("text/event-stream")) {
    throw new ApiClientError(
      "The local branespace node returned an invalid event stream.",
      "invalid_json",
      response.status,
    );
  }
  const reader = response.body?.getReader();
  if (reader === undefined) {
    throw new ApiClientError(
      "The local branespace node returned an unavailable event stream.",
      "network",
      response.status,
    );
  }
  const maximum = options.maxEventBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
  if (!Number.isInteger(maximum) || maximum < 1) {
    throw new TypeError("Event stream item bound is invalid.");
  }
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const encoder = new TextEncoder();
  let buffer = "";
  try {
    while (true) {
      const chunk = await reader.read();
      buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const source = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        if (encoder.encode(source).byteLength > maximum) {
          throw new ApiClientError(
            "The local branespace node returned an oversized event.",
            "response_too_large",
            response.status,
          );
        }
        dispatchTextEvent(source, options.onEvent);
        boundary = buffer.indexOf("\n\n");
      }
      if (encoder.encode(buffer).byteLength > maximum) {
        throw new ApiClientError(
          "The local branespace node returned an oversized event.",
          "response_too_large",
          response.status,
        );
      }
      if (chunk.done) {
        return;
      }
    }
  } catch (error) {
    if (error instanceof ApiClientError || error instanceof TypeError) {
      throw error;
    }
    throw requestFailure(options.signal);
  } finally {
    reader.releaseLock();
  }
}

async function sendJson<T>(
  method: "PUT" | "PATCH" | "DELETE",
  path: string,
  options: JsonPostRequestOptions,
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await (options.fetchImpl ?? fetch)(url, {
      method,
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...options.headers,
      },
      body: JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch {
    throw requestFailure(options.signal);
  }

  return parseJsonResponse<T>(response, options);
}

async function parseJsonResponse<T>(
  response: Response,
  options: JsonRequestOptions,
): Promise<T> {
  if (
    !response.ok &&
    !(options.acceptedStatuses ?? []).includes(response.status)
  ) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
      await allowedErrorDetail(response, options.errorDetails?.[response.status]),
    );
  }

  const maximum = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
  if (!Number.isInteger(maximum) || maximum < 1) {
    throw new TypeError("JSON response bound is invalid.");
  }
  const declaredLength = response.headers.get("Content-Length");
  if (
    declaredLength !== null &&
    /^[0-9]+$/.test(declaredLength) &&
    Number(declaredLength) > maximum
  ) {
    throw new ApiClientError(
      "The local branespace node returned an oversized response.",
      "response_too_large",
      response.status,
    );
  }

  let source: string;
  try {
    source = await response.text();
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
  if (new TextEncoder().encode(source).byteLength > maximum) {
    throw new ApiClientError(
      "The local branespace node returned an oversized response.",
      "response_too_large",
      response.status,
    );
  }
  try {
    return JSON.parse(source) as T;
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}

/** Opt-in codes only: never retain or display arbitrary HTTP error bodies. */
async function allowedErrorDetail(response: Response, allowed?: readonly string[]): Promise<string | undefined> {
  if (!allowed?.length || !response.body) return;
  const reader = response.body.getReader();
  let size = 0;
  const chunks: Uint8Array[] = [];
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 1_024) return;
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    // Recognize the one literal code field, including no duplicate members.
    // Anything else remains the original generic HTTP error.
    const match = /^[ \t\r\n]*\{[ \t\r\n]*"detail"[ \t\r\n]*:[ \t\r\n]*"([A-Za-z0-9_.:-]+|Not Found)"[ \t\r\n]*\}[ \t\r\n]*$/.exec(
      new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes),
    );
    if (match?.[1] && allowed.includes(match[1])) return match[1];
  } catch { /* An unreadable error body keeps the original HTTP classification. */ }
  finally { void reader.cancel().catch(() => undefined); reader.releaseLock(); }
}

function requestFailure(signal: AbortSignal | undefined): ApiClientError {
  return signal?.aborted === true
    ? new ApiClientError(
        signal.reason instanceof DOMException && signal.reason.name === "TimeoutError"
          ? "The local request timed out. Try again."
          : "The local request was cancelled.",
        "aborted",
      )
    : new ApiClientError(
        "Unable to reach the local branespace node.",
        "network",
      );
}

function dispatchTextEvent(
  source: string,
  onEvent: (event: TextEventStreamEvent) => void,
): void {
  const lines = source.replaceAll("\r\n", "\n").split("\n");
  let event = "message";
  let id: string | null = null;
  const data: string[] = [];
  for (const line of lines) {
    if (line === "" || line.startsWith(":")) continue;
    const separator = line.indexOf(":");
    const field = separator < 0 ? line : line.slice(0, separator);
    const value =
      separator < 0
        ? ""
        : line.slice(separator + 1).replace(/^ /, "");
    if (field === "event") event = value;
    else if (field === "id") id = value;
    else if (field === "data") data.push(value);
  }
  if (data.length > 0) onEvent({ event, id, data: data.join("\n") });
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}
