export type ApiClientErrorKind = "http" | "invalid_json" | "network";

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
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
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
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}

export async function putJson<T>(
  path: string,
  options: JsonPutRequestOptions,
): Promise<T> {
  return sendJson<T>("PUT", path, options);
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
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  return parseJsonResponse<T>(response);
}

async function sendJson<T>(
  method: "PUT",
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
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  return parseJsonResponse<T>(response);
}

async function parseJsonResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}
