import { ManagedConversationError } from "../../contracts/onboarding/managedConversations";
import type { ManagedQueueOperations } from "../../contracts/onboarding/managedQueue";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import * as codec from "./managedQueueCodec";
const ERRORS = {
  401: ["managed_conversation.authentication_required"],
  409: ["managed_conversation.outcome_unknown", "managed_conversation.inspection_required", "managed_conversation.busy", "managed_conversation.conflict"],
  503: ["managed_conversation.unavailable"],
};
function input<T>(validate: () => T): T { try { return validate(); } catch { throw new ManagedConversationError("invalid_request"); } }
export function createManagedQueueOperations(client: TrustedRouteClient): ManagedQueueOperations {
  async function post<T>(path: string, body: unknown, parse: (value: unknown) => T, mutation = false, signal?: AbortSignal): Promise<T> {
    const deadline = AbortSignal.timeout(30_000);
    try { return parse(await client.post(path, { body, maxResponseBytes: 131072, errorDetails: ERRORS, signal: signal ? AbortSignal.any([signal, deadline]) : deadline })); }
    catch (error) {
      if (error instanceof ApiClientError) {
        const codes = { "managed_conversation.authentication_required": "authentication_required", "managed_conversation.outcome_unknown": "outcome_unknown",
          "managed_conversation.inspection_required": "inspection_required", "managed_conversation.busy": "busy", "managed_conversation.conflict": "conflict", "managed_conversation.unavailable": "unavailable" } as const;
        if (error.detailCode && Object.hasOwn(codes, error.detailCode)) throw new ManagedConversationError(codes[error.detailCode as keyof typeof codes]);
        if (error.kind === "invalid_request" || (error.kind === "http" && error.status === 422)) throw new ManagedConversationError("invalid_request");
        if (error.kind === "http" && error.status === 401) throw new ManagedConversationError("authentication_required");
      }
      if (mutation) throw new ManagedConversationError("outcome_unknown");
      if (error instanceof ManagedConversationError) throw error;
      throw new ManagedConversationError("unavailable");
    }
  }
  const base = (context: string, conversation: string) => input(() => `/api/v1/managed/contexts/${codec.uuid(context)}/conversations/${codec.uuid(conversation)}/inputs`);
  const item = (context: string, conversation: string, id: string) => `${base(context, conversation)}/${input(() => codec.uuid(id))}`;
  const changed = (value: unknown, conversation: string, id: string) => { const v = codec.record(value, ["input"]); return Object.freeze({ input: codec.metadata(v.input, conversation, id) }); };
  return Object.freeze<ManagedQueueOperations>({
    async recipient(context, conversation, request, options) {
      const path = base(context, conversation);
      const body = input(() => { const v = codec.record(request, ["preset_id", "preset_revision"]); return {
        preset_id: codec.pattern(v.preset_id, /^preset_[0-9a-f]{32}$/), preset_revision: codec.pattern(v.preset_revision, /^rev_[0-9a-f]{32}$/),
      }; });
      return post(`${path}/recipient`, body, v => codec.recipient(v, conversation, body.preset_id, body.preset_revision), false, options?.signal);
    },
    query: async (context, conversation, options) => post(`${base(context, conversation)}/query`, {}, v => codec.page(v, conversation), false, options?.signal),
    inspect: async (context, conversation, id, options) => post(`${item(context, conversation, id)}/inspect`, {}, v => codec.detail(v, conversation, id), false, options?.signal),
    async enqueue(context, conversation, request) {
      const path = base(context, conversation);
      const body = input(() => {
        if (!request || typeof request !== "object" || Array.isArray(request)) return codec.invalid();
        const { input_id, ...selection } = request;
        return { input_id: codec.uuid(input_id), ...codec.command(selection) };
      });
      return post(`${path}/enqueue`, body, value => { const v = codec.record(value, ["input", "duplicate"]); return Object.freeze({ input: codec.metadata(v.input, conversation, body.input_id), duplicate: codec.bool(v.duplicate) }); }, true);
    },
    async edit(context, conversation, id, request) {
      const path = item(context, conversation, id);
      const body = input(() => { const v = codec.record(request, ["expected_revision", "text_blocks"]); return { expected_revision: codec.integer(v.expected_revision), text_blocks: codec.blocks(v.text_blocks) }; });
      return post(`${path}/edit`, body, v => changed(v, conversation, id), true);
    },
    async reorder(context, conversation, id, request) {
      const path = item(context, conversation, id);
      const body = input(() => { const v = codec.record(request, ["expected_revision", "direction"]); return { expected_revision: codec.integer(v.expected_revision), direction: codec.oneOf(v.direction, ["earlier", "later"]) }; });
      return post(`${path}/reorder`, body, v => changed(v, conversation, id), true);
    },
    remove: async (context, conversation, id, revision) => post(`${item(context, conversation, id)}/remove`, { expected_revision: input(() => codec.integer(revision)) }, v => { const result = changed(v, conversation, id); if (result.input.state !== "removed") return codec.invalid(); return result; }, true),
    async control(context, conversation, request) {
      const path = base(context, conversation);
      const body = input(() => { const v = codec.record(request, ["expected_revision", "paused"]); return { expected_revision: codec.integer(v.expected_revision, 0), paused: codec.bool(v.paused) }; });
      return post(`${path}/control`, body, v => codec.controlled(v, conversation, body.paused), true);
    },
  });
}
