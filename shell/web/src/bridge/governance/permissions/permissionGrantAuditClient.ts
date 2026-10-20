import { fetchJson } from "../../transport/apiClient";
import {
  type PermissionGrantAuditResponse,
  parsePermissionGrantAuditResponse,
} from "../../../contracts/governance/permissions/permissionGrantAudit";

export async function fetchPermissionGrantAudit(options: {
  apiBase?: string;
  signal?: AbortSignal;
} = {}): Promise<PermissionGrantAuditResponse> {
  const query = new URLSearchParams({ limit: "50" });
  const payload = await fetchJson<unknown>(
    `/api/v1/permission-grants/audit?${query.toString()}`,
    {
      apiBase: options.apiBase,
      signal: options.signal,
    },
  );
  return parsePermissionGrantAuditResponse(payload);
}
