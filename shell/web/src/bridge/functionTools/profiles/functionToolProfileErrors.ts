import { ApiClientError } from "../../transport/apiClient";

export const PROFILE_TOOLS_CHANGED_HTTP = { 409: ["profile_tools_changed"] } as const;
export const PROFILE_GRANT_REVIEW_HTTP = { 409: ["profile_tools_changed", "profile_catalog_expired"] } as const;

export function isProfileCatalogExpiredHttp(error: unknown): boolean {
  return error instanceof ApiClientError && error.kind === "http" &&
    error.status === 409 && error.detailCode === "profile_catalog_expired";
}

export function isProfileToolsChangedHttp(error: unknown): boolean {
  return error instanceof ApiClientError && error.kind === "http" &&
    error.status === 409 && error.detailCode === "profile_tools_changed";
}
