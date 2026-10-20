import { fetchJson } from "../../transport/apiClient";
import {
  type PermissionDecisionResponse,
  parsePermissionDecisionResponse,
} from "../../../contracts/governance/permissions/permissionDecision";

const PERMISSION_GATE_CALLER_PLUGIN_ID = [
  "ai.branespace.system",
  "permission_gate_probe_caller",
].join(".");
const PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe";

export async function fetchPermissionDecision(options: {
  apiBase?: string;
  signal?: AbortSignal;
} = {}): Promise<PermissionDecisionResponse> {
  const query = new URLSearchParams({
    caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID,
    capability_name: PERMISSION_GATE_CAPABILITY_NAME,
  });
  const payload = await fetchJson<unknown>(
    `/api/v1/permission-decisions/inspect?${query.toString()}`,
    {
      apiBase: options.apiBase,
      signal: options.signal,
    },
  );
  return parsePermissionDecisionResponse(payload);
}
