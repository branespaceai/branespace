export type ApiClientErrorKind =
  | "http"
  | "invalid_json"
  | "network"
  | "aborted"
  | "response_too_large";

const DEFAULT_MAX_RESPONSE_BYTES = 4_194_304;

export class ApiClientError extends Error {
  readonly kind: ApiClientErrorKind;
  readonly status: number | undefined;

  constructor(message: string, kind: ApiClientErrorKind, status?: number) {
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
}

export interface JsonPostRequestOptions extends JsonRequestOptions {
  body: unknown;
  headers?: Record<string, string>;
}

export type JsonPutRequestOptions = JsonPostRequestOptions;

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

export async function postJson<T>(
  path: string,
  options: JsonPostRequestOptions,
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

async function sendJson<T>(
  method: "PUT" | "DELETE",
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

function requestFailure(signal: AbortSignal | undefined): ApiClientError {
  return signal?.aborted === true
    ? new ApiClientError("The local request was cancelled.", "aborted")
    : new ApiClientError(
        "Unable to reach the local branespace node.",
        "network",
      );
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}
