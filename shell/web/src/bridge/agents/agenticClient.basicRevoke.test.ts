import { describe, expect, test, vi } from "vitest";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createAgenticHostOperations } from "./agenticClient";
import {
  AGENT_PROVIDER, MODEL_ID, MODEL_PROVIDER, PRESET_ID, PRESET_REVISION,
  SESSION_EXECUTION_PROFILE, modelAuthority, routeClient, toolAuthoritySelection,
} from "./agenticClient.test.fixture";

describe("reviewed Basic revocation", () => {
  const basic = {
    agentProviderId: AGENT_PROVIDER, expectedAgentProviderPluginId: "ai.branespace.agent",
    modelProviderId: MODEL_PROVIDER, expectedModelProviderPluginId: "ai.branespace.model",
    modelId: MODEL_ID, executionProfile: SESSION_EXECUTION_PROFILE,
  };
  const preset = { ...basic, presetId: PRESET_ID, expectedPresetRevision: PRESET_REVISION };
  const digest = `sha256:${"4".repeat(64)}`;
  const reviewed = { ...preset, expectedCompactionScopeDigest: digest };
  const contextual = "agent.run.single_move.conversation_history.contextual.v1" as const;

  function response(target: string, profile: typeof SESSION_EXECUTION_PROFILE | typeof contextual) {
    const value = modelAuthority("revoke", "revoked", profile);
    const grants = [
      ...value.required_grants,
      { kind: "context_compaction", authority_scope_schema_id: "context.compact.authority_scope.v1",
        authority_scope_digest: digest },
      { kind: "compaction_summary", authority_scope_schema_id: "model.infer.authority_scope.v1",
        authority_scope_digest: `sha256:${"5".repeat(64)}` },
    ];
    return { ...value, required_grants: grants.map(grant => ({
      ...grant, state: grant.kind === target ? "revoked" : "active",
    })) };
  }

  function bridge() {
    const remove = vi.fn<TrustedRouteClient["delete"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), vi.fn(), vi.fn(), remove));
    const operations = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "basic" });
    return { remove, host, operations };
  }

  test.each([undefined, "leaf_model", "conversation_history", "context_compaction", "compaction_summary"] as const)(
    "revokes exactly one grant (%s), defaulting the composer to conversation history", async grantKind => {
      const { remove, host, operations } = bridge();
      const target = grantKind ?? "conversation_history";
      const selection = { ...reviewed, executionProfile: grantKind ? contextual : SESSION_EXECUTION_PROFILE };
      remove.mockResolvedValueOnce(response(target, selection.executionProfile));
      const result = await operations.revokeModelOnlyRunAuthority({ selection, grantKind });
      expect(remove).toHaveBeenCalledExactlyOnceWith("/api/v1/agent-runs/model-authority",
        expect.objectContaining({ body: {
          agent_provider_id: AGENT_PROVIDER, expected_agent_provider_plugin_id: basic.expectedAgentProviderPluginId,
          model_provider_id: MODEL_PROVIDER, expected_model_provider_plugin_id: basic.expectedModelProviderPluginId,
          model_id: MODEL_ID, execution_profile: selection.executionProfile,
          preset_id: PRESET_ID, expected_preset_revision: PRESET_REVISION,
          expected_compaction_scope_digest: digest, grant_kind: target,
        } }));
      expect(result.requiredGrants.filter(grant => grant.state !== "active").map(grant => grant.kind)).toEqual([target]);
      host.clear();
    },
  );

  test("rejects unreviewed, incomplete and out-of-profile revocations before dispatch", async () => {
    const { remove, host, operations } = bridge();
    for (const selection of [basic, preset, { ...reviewed, expectedPresetRevision: "" },
      { ...reviewed, expectedCompactionScopeDigest: "unknown" }]) {
      await expect(operations.revokeModelOnlyRunAuthority({ selection, grantKind: "leaf_model" })).rejects.toThrow(TypeError);
    }
    await expect(operations.revokeModelOnlyRunAuthority({ selection: preset })).rejects.toThrow(TypeError);
    await expect(operations.revokeModelOnlyRunAuthority({ selection: reviewed, grantKind: "web_search" })).rejects.toThrow(TypeError);
    await expect(operations.revokeModelOnlyRunAuthority({ selection: toolAuthoritySelection(), grantKind: "context_compaction" })).rejects.toThrow(TypeError);
    expect(remove).not.toHaveBeenCalled();
    host.clear();
  });

  test("rejects unconfirmed revocation without retrying", async () => {
    const { remove, host, operations } = bridge();
    const revoke = () => operations.revokeModelOnlyRunAuthority({ selection: reviewed, grantKind: "leaf_model" });
    const stale = response("leaf_model", SESSION_EXECUTION_PROFILE);
    stale.required_grants[2]!.authority_scope_digest = `sha256:${"6".repeat(64)}`;
    const inconsistent = { ...response("leaf_model", SESSION_EXECUTION_PROFILE), grant_found: false };
    remove.mockResolvedValueOnce(stale)
      .mockResolvedValueOnce(inconsistent)
      .mockResolvedValueOnce(response("conversation_history", SESSION_EXECUTION_PROFILE))
      .mockRejectedValueOnce(new Error("lost reply"));
    await expect(revoke()).rejects.toThrow("Compaction authorization review changed");
    await expect(revoke()).rejects.toThrow(TypeError);
    await expect(revoke()).rejects.toThrow(TypeError);
    await expect(revoke()).rejects.toThrow("lost reply");
    expect(remove).toHaveBeenCalledTimes(4);
    host.clear();
  });
});
