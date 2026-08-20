export interface TrustedRouteRequestOptions {
  signal?: AbortSignal;
  headers?: Record<string, string>;
  acceptedStatuses?: readonly number[];
  maxResponseBytes?: number;
}

export interface TrustedRoutePostOptions extends TrustedRouteRequestOptions {
  body: unknown;
}

/**
 * Internal construction seam for fixed route clients. Implementations retain
 * authority in their own closure; contribution code receives only the exact
 * operations returned by each route-client factory.
 */
export interface TrustedRouteClient {
  get(path: string, options?: TrustedRouteRequestOptions): Promise<unknown>;
  post(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  put(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  delete(path: string, options: TrustedRoutePostOptions): Promise<unknown>;
  postWithoutBody(
    path: string,
    options?: TrustedRouteRequestOptions,
  ): Promise<unknown>;
}
