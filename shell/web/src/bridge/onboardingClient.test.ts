import { describe, expect, test, vi } from "vitest";

import { createOnboardingOperations } from "./onboardingClient";
import type {
  TrustedRouteClient,
  TrustedRoutePostOptions,
} from "./trustedRouteClient";

describe("onboarding trusted route client", () => {
  test("reads the closed recommendation and submits credentials only in the onboarding body", async () => {
    const post = vi.fn(async (path: string, _options: TrustedRoutePostOptions) => {
      if (path === "/api/v1/connections/onboard") {
        return { result_state: "completed", connection: { connection_id: "conn_test" } };
      }
      return { preset: preset() };
    });
    const client: TrustedRouteClient = {
      get: vi.fn(async () => onboarding()),
      post,
      put: vi.fn(async () => ({ default: { preset_id: "preset_00000000000000000000000000000000" } })),
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    };
    const operations = createOnboardingOperations(client);

    const snapshot = await operations.inspectOnboarding();
    expect(snapshot.providers.map((provider) => provider.supportState)).toEqual([
      "supported",
      "contract_only",
    ]);

    await operations.onboardConnection({
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      displayName: "OpenAI",
      settings: {},
      secretValues: { api_key: "test-only-secret" },
    });
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/connections/onboard");
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: {
        secret_values: { api_key: "test-only-secret" },
        explicit_secret_refs: {},
        set_default: true,
      },
    });
  });
});

function onboarding() {
  const plugin = {
    plugin_id: "ai.branespace.core.models",
    label: "Models",
    required: true,
    source_discovered: true,
    installed: true,
    enabled: true,
    activated: true,
    runtime_loaded: true,
  };
  return {
    schema_version: 1,
    contribution_id: "ai.branespace.shell.onboarding",
    state: "needs_setup",
    has_default_preset: false,
    restart_required: false,
    agent_plugin_id: "ai.branespace.core.agentic_engine",
    agent_provider_id: "ai.branespace.core.agentic_engine.agent_run",
    ollama_cli_available: false,
    ollama_download_url: "https://ollama.com/download",
    foundations: [plugin],
    providers: [
      {
        ...plugin,
        provider_key: "openai",
        label: "OpenAI",
        kind: "cloud",
        support_state: "supported",
        model_provider_id: "ai.branespace.provider.openai.default",
        connection_type_id: "ai.branespace.provider.openai.connection.account",
        required_secret_names: ["api_key"],
        suggested_model_ids: ["gpt-5.5"],
        connection_configured: false,
        default_connection_available: false,
      },
      {
        ...plugin,
        provider_key: "anthropic",
        label: "Anthropic",
        kind: "cloud",
        support_state: "contract_only",
        model_provider_id: null,
        connection_type_id: "ai.branespace.provider.anthropic.connection.account",
        required_secret_names: ["api_key"],
        suggested_model_ids: [],
        connection_configured: false,
        default_connection_available: false,
      },
    ],
  };
}

function preset() {
  return {
    preset_id: "preset_00000000000000000000000000000000",
    display_name: "OpenAI",
    agent_provider_id: "ai.branespace.core.agentic_engine.agent_run",
    agent_provider_plugin_id: "ai.branespace.core.agentic_engine",
    model_provider_id: "ai.branespace.provider.openai.default",
    model_provider_plugin_id: "ai.branespace.provider.openai",
    model_id: "gpt-5.5",
    revision: "rev_00000000000000000000000000000000",
    availability: "available",
    availability_reason: null,
  };
}
