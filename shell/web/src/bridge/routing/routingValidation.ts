import { requireExactRecord } from "../agents/agenticProjectionValidation";
import type { RoutingTargetFamily } from "../../contracts/routing/routingProfiles";

export { requireExactRecord as record };
export function text(value: unknown, maximum: number, empty = false): string {
  if (typeof value !== "string" || (!empty && value.length === 0) || /[\uD800-\uDFFF]/u.test(value) || new TextEncoder().encode(value).length > maximum) throw new TypeError("Routing text is invalid.");
  return value;
}
export function profileText(value: unknown, maximum: number, empty = false): string {
  const result = text(value, maximum, empty);
  if (result !== result.trim()) throw new TypeError("Routing profile text is invalid.");
  return result;
}
export function displayText(value: unknown, maximum: number): string {
  const result = text(value, maximum * 4);
  if (Array.from(result).length > maximum) throw new TypeError("Routing display text is invalid.");
  return result;
}
export function identity(value: unknown): string {
  const result = text(value, 255);
  if (!/^[A-Za-z0-9_.:-]+$/.test(result)) throw new TypeError("Routing identity is invalid.");
  return result;
}
export function profileId(value: unknown): string {
  const result = text(value, 39);
  if (!/^preset_[0-9a-f]{32}$/.test(result)) throw new TypeError("Routing profile identity is invalid.");
  return result;
}
export function revision(value: unknown): string {
  const result = text(value, 36);
  if (!/^rev_[0-9a-f]{32}$/.test(result)) throw new TypeError("Routing profile revision is invalid.");
  return result;
}
export function digest(value: unknown): string {
  const result = text(value, 71);
  if (!/^sha256:[0-9a-f]{64}$/.test(result)) throw new TypeError("Routing digest is invalid.");
  return result;
}
export function uuid(value: unknown): string {
  const result = text(value, 36);
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(result)) throw new TypeError("Routing UUID is invalid.");
  return result;
}
export function integer(value: unknown, minimum = 0, maximum = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < minimum || value > maximum) throw new TypeError("Routing integer is invalid.");
  return value;
}
export function oneOf<const T extends readonly string[]>(value: unknown, allowed: T): T[number] {
  if (typeof value !== "string" || !allowed.includes(value)) throw new TypeError("Routing state is invalid.");
  return value as T[number];
}
export function nullable<T>(value: unknown, parse: (value: unknown) => T): T | null { return value === null ? null : parse(value); }
export function boolean(value: unknown): boolean { if (typeof value !== "boolean") throw new TypeError("Routing boolean is invalid."); return value; }
export function array(value: unknown, minimum = 0, maximum = 100): unknown[] {
  if (!Array.isArray(value) || value.length < minimum || value.length > maximum) throw new TypeError("Routing collection is invalid.");
  return value;
}
export function timestamp(value: unknown): string {
  const result = text(value, 64);
  if (!Number.isFinite(Date.parse(result))) throw new TypeError("Routing timestamp is invalid.");
  return result;
}
export function family(value: unknown): RoutingTargetFamily {
  return oneOf(value, ["agent.run.composition_preset.model_only.v1", "agent.run.composition_preset.sequential_function_tools_trusted_host.v1", "agent.run.composition_preset.sequential_trusted_host.v5"]);
}
