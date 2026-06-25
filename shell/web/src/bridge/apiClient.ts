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
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

export interface JsonPostRequestOptions extends JsonRequestOptions {
  body: unknown;
  headers?: Record<string, string>;
}

export async function fetchJson<T>(
  path: string,
  options: JsonRequestOptions = {},
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await fetch(url, {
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
    response = await fetch(url, {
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

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}
