export type ConversationMode = "new" | "reuse";
export interface ScheduleRule {
  frequency: "once" | "hourly" | "daily" | "weekly" | "monthly";
  timezone: string; hour: number; minute: number; weekday: number; monthday: number; once_at: string;
}
export interface ScheduleDefinition {
  title: string; provider_id: string; rule: ScheduleRule; conversation_mode: ConversationMode;
  family: "ordinary" | "function_tools" | "routing";
  submission: Record<string, unknown>;
}
export interface ScheduledOccurrence {
  occurrence_id: string; definition_id: string; revision: number; due_at: string;
  state: "claimed" | "running" | "completed" | "failed" | "cancelled" | "outcome_unknown" | "skipped";
  session_id: string | null; turn_id: string | null; reason: string | null;
  conversation_deleted: boolean;
  historical: boolean;
}
export interface ScheduledTask {
  schedule_id: string; revision: number; definition_id: string;
  state: "active" | "paused" | "completed" | "missed" | "deleted";
  next_at: string | null; conversation_id: string | null; reason: string | null;
  definition: ScheduleDefinition; occurrences: ScheduledOccurrence[];
  requires_review: boolean;
}
export interface SchedulerSnapshot {
  tasks: ScheduledTask[];
  providers: { provider_id: string; plugin_id: string; conversation_mode: ConversationMode }[];
  error: string | null;
}
export interface ScheduleProfile {
  id: string; revision: string; label: string; family: ScheduleDefinition["family"];
}
export interface SchedulerOperations {
  snapshot(signal?: AbortSignal): Promise<SchedulerSnapshot>;
  profiles(signal?: AbortSignal): Promise<ScheduleProfile[]>;
  save(input: { schedule_id: string; expected_revision: number; definition: ScheduleDefinition; active: boolean }, signal?: AbortSignal): Promise<SchedulerSnapshot>;
  control(task: ScheduledTask, action: "pause" | "resume" | "delete", signal?: AbortSignal): Promise<SchedulerSnapshot>;
}
