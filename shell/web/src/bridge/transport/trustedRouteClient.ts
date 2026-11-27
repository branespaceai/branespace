export interface TrustedRouteRequestOptions {
  signal?: AbortSignal;
  headers?: Record<string, string>;
  acceptedStatuses?: readonly number[];
  maxResponseBytes?: number;
  errorDetails?: Readonly<Record<number, readonly string[]>>;
}

export interface TrustedRoutePostOptions extends TrustedRouteRequestOptions {
  body: unknown;
  redirect?: "error";
}

export interface TrustedRouteBinaryPostOptions
  extends TrustedRouteRequestOptions {
  body: Blob;
  contentType: string;
}

export interface TrustedRouteStreamEvent {
  readonly event: string;
  readonly data: string;
  readonly id: string | null;
}

export interface TrustedRouteStreamOptions extends TrustedRouteRequestOptions {
  onEvent(event: TrustedRouteStreamEvent): void;
  maxEventBytes?: number;
}

/**
 * Internal construction seam for fixed route clients. Implementations retain
 * authority in their own closure; contribution code receives only the exact
 * operations returned by each route-client factory.
 */
export interface TrustedRouteClient {
  get(path: string, options?: TrustedRouteRequestOptions): Promise<unknown>;
  getBinary?(
    path: string,
    options?: TrustedRouteRequestOptions,
  ): Promise<Blob>;
  post(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  postJsonBinary?(path: string, options: TrustedRoutePostOptions): Promise<Blob>;
  postBinary(
    path: string,
    options: TrustedRouteBinaryPostOptions,
  ): Promise<unknown>;
  put(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  patch?(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  delete(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  postWithoutBody(
    path: string,
    options?: TrustedRouteRequestOptions,
  ): Promise<unknown>;
  stream?(path: string, options: TrustedRouteStreamOptions): Promise<void>;
}
