import type { ScheduleProfile, SchedulerOperations, SchedulerSnapshot } from "../../contracts/agents/scheduling";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createFunctionToolProfileOperations } from "../functionTools/profiles/functionToolClient";
import { createRoutingProfileOperations } from "../routing/routingProfileClient";
import { parseCompositionPresetCatalog } from "../agents/agenticProfileProjections";
import { requireExactRecord, requireRecord } from "../agents/agenticProjectionValidation";
import { uuid } from "../routing/routingValidation";

const ROOT = "/api/v1/scheduled-tasks";
export function createSchedulerOperations(client: TrustedRouteClient,
  current: () => WebShellPresenterSessionMetadata): SchedulerOperations {
  function headers(mutation = false) {
    const parent = current();
    return { "Branespace-Presenter-Session-Id": parent.presenterSessionId, ...(mutation ? { Origin: parent.shellOrigin } : {}) };
  }
  async function write(path: string, body: unknown, signal?: AbortSignal) {
    const parent = current();
    const result = await client.post(ROOT + path, { body, signal, headers: headers(true), maxResponseBytes: 16_777_216 });
    if (current() !== parent) throw new Error("Scheduling authority changed. Refresh the task list.");
    return parseSnapshot(result);
  }
  return {
    async snapshot(signal) {
      return parseSnapshot(await client.get(ROOT, { signal, headers: headers(), maxResponseBytes: 16_777_216 }));
    },
    save(input, signal) { uuid(input.schedule_id); return write("", input, signal); },
    control(task, action, signal) {
      return write(`/${uuid(task.schedule_id)}/control`, { expected_revision: task.revision, action }, signal);
    },
    async profiles(signal) {
      const [basic, agents, routers] = await Promise.all([
        client.get("/api/v1/agent-run-composition-presets?limit=100", { signal, maxResponseBytes: 1_048_576 }).then(parseCompositionPresetCatalog),
        createFunctionToolProfileOperations(client).listFunctionToolProfiles({ limit: 100, signal }),
        createRoutingProfileOperations(client, current).listProfiles({ limit: 100, signal }),
      ]);
      if (agents.nextAfterPresetId !== null || routers.nextAfterProfileId !== null)
        throw new Error("The Profile list is incomplete. Reduce the number of saved Profiles before scheduling.");
      return [
        ...routers.profiles.filter(p => p.status === "active").map(p => ({ id: p.profileId, revision: p.revision, label: `${p.displayName} · Router`, family: "routing" as const })),
        ...agents.presets.filter(p => p.status === "active" && p.availability !== "unavailable").map(p => ({ id: p.presetId, revision: p.revision, label: `${p.displayName} · Agent`, family: "function_tools" as const })),
        ...basic.presets.filter(p => p.availability === "available").map(p => ({ id: p.presetId, revision: p.revision, label: `${p.displayName} · Basic Inference`, family: "ordinary" as const })),
      ] satisfies ScheduleProfile[];
    },
  };
}

export function parseSnapshot(value: unknown): SchedulerSnapshot {
  const data = requireExactRecord(value, ["tasks", "providers", "error"]);
  if (!Array.isArray(data.tasks) || data.tasks.length > 100 || !Array.isArray(data.providers) ||
    (data.error !== null && typeof data.error !== "string")) throw new Error("Invalid scheduling snapshot.");
  for (const raw of data.tasks) {
    const task = requireRecord(raw, "Scheduled task"); uuid(task.schedule_id); uuid(task.definition_id);
    if (!Number.isInteger(task.revision) || Number(task.revision) < 1 ||
      !["active", "paused", "completed", "missed", "deleted"].includes(String(task.state)) ||
      typeof task.requires_review !== "boolean" ||
      !Array.isArray(task.occurrences) || task.occurrences.length > 100) throw new Error("Invalid scheduled task.");
    const definition = requireRecord(task.definition, "Schedule definition");
    if (typeof definition.title !== "string" || typeof definition.provider_id !== "string" ||
      !["new", "reuse"].includes(String(definition.conversation_mode))) throw new Error("Invalid scheduled definition.");
    requireRecord(definition.rule, "Recurrence"); requireRecord(definition.submission, "Scheduled instructions");
    for (const rawOccurrence of task.occurrences) {
      const run = requireRecord(rawOccurrence, "Scheduled occurrence"); uuid(run.occurrence_id);
      if (typeof run.conversation_deleted !== "boolean") throw new Error("Invalid conversation deletion status.");
      if (typeof run.historical !== "boolean") throw new Error("Invalid occurrence history status.");
      if (run.session_id !== null) uuid(run.session_id);
      if (run.turn_id !== null) uuid(run.turn_id);
      if (typeof run.due_at !== "string" || !Number.isFinite(Date.parse(run.due_at))) throw new Error("Invalid occurrence time.");
    }
  }
  return data as unknown as SchedulerSnapshot;
}
