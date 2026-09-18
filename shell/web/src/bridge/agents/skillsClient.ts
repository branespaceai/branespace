import type { SkillDescriptor, SkillOperations } from "../../contracts/agents/skills";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const fields = ["id", "plugin_id", "plugin_version", "name", "description", "manifest_digest", "runtime_artifact_revision"];

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Invalid skills response.");
  return value as Record<string, unknown>;
}

function descriptor(value: unknown): SkillDescriptor {
  const item = record(value);
  if (Object.keys(item).length !== fields.length || fields.some((key) =>
    typeof item[key] !== "string" || !(item[key] as string).length || (item[key] as string).length > 1024
  ) || item.id !== `${item.plugin_id}:${item.name}`) throw new TypeError("Invalid skill descriptor.");
  for (const key of ["manifest_digest", "runtime_artifact_revision"]) {
    if (!/^sha256:[a-f0-9]{64}$/.test(item[key] as string)) throw new TypeError("Invalid skill revision.");
  }
  return Object.freeze(item) as unknown as SkillDescriptor;
}

export function createSkillOperations(client: TrustedRouteClient): SkillOperations {
  return Object.freeze({
    async list(signal?: AbortSignal) {
      const value = record(await client.get("/api/v1/skills", { signal, maxResponseBytes: 524288 }));
      if (!Array.isArray(value.skills) || value.skills.length > 128) throw new TypeError("Invalid skills catalog.");
      return value.skills.map(descriptor);
    },
    async read(id: string, signal?: AbortSignal) {
      const value = record(await client.get(`/api/v1/skills/${encodeURIComponent(id)}/package`, {
        signal, maxResponseBytes: 12 * 1024 * 1024,
      }));
      const skill = descriptor(value.skill);
      const files = record(value.files);
      if (skill.id !== id || typeof value.editable !== "boolean" || Object.keys(files).length > 256 ||
          Object.values(files).some((value) => typeof value !== "string")) throw new TypeError("Invalid skill package.");
      return { skill, files: files as Record<string, string>, editable: value.editable };
    },
    async save(input: Parameters<SkillOperations["save"]>[0]) {
      const value = record(await client.post("/api/v1/skills", { body: input, maxResponseBytes: 16384 }));
      if (typeof value.plugin_id !== "string" || typeof value.runtime_artifact_revision !== "string") {
        throw new TypeError("The skill save result could not be verified; refresh Skills before trying again.");
      }
    },
  });
}

export function encodeSkillBytes(bytes: Uint8Array): string {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  return btoa(binary);
}

export function decodeSkillText(value: string): string {
  return new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(atob(value), (c) => c.charCodeAt(0)));
}
