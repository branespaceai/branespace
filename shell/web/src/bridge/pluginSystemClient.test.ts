import { describe, expect, test, vi } from "vitest";

import { fetchActivatedSettingsCatalog } from "./pluginSystemClient";

const DIGEST = `sha256:${"a".repeat(64)}`;

describe("Activated connection catalog bridge", () => {
  test("parses provider-neutral connection declarations and sorts requirements", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          activated_plugin_count: 1,
          settings_schema_count: 0,
          connection_type_count: 1,
          lifecycle_error: null,
          activation_error: null,
          settings_schemas: [],
          connection_types: [
            {
              plugin_id: "ai.branespace.example",
              connection_type_id:
                "ai.branespace.example.connection.account",
              display_name: "Example account",
              aliases: ["example"],
              settings_schema: {
                type: "object",
                additionalProperties: false,
                properties: {},
              },
              secret_requirements: {
                token: {
                  kind: "token",
                  required: false,
                  display_name: "Token",
                },
                api_key: {
                  kind: "api_key",
                  required: true,
                  display_name: "API key",
                },
              },
              advertised_roles: ["model.infer"],
              default_recommended: true,
              digest: DIGEST,
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(
      fetchActivatedSettingsCatalog({ fetchImpl }),
    ).resolves.toMatchObject({
      connectionTypeCount: 1,
      connectionTypes: [
        {
          pluginId: "ai.branespace.example",
          displayName: "Example account",
          secretRequirements: [
            { name: "api_key", required: true, displayName: "API key" },
            { name: "token", required: false, displayName: "Token" },
          ],
          advertisedRoles: ["model.infer"],
          defaultRecommended: true,
        },
      ],
    });
  });

  test("rejects inconsistent connection counts and unknown requirement fields", async () => {
    const response = {
      activated_plugin_count: 1,
      settings_schema_count: 0,
      connection_type_count: 2,
      lifecycle_error: null,
      activation_error: null,
      settings_schemas: [],
      connection_types: [
        {
          plugin_id: "ai.branespace.example",
          connection_type_id: "ai.branespace.example.connection.account",
          display_name: "Example account",
          aliases: [],
          settings_schema: {},
          secret_requirements: {
            api_key: {
              kind: "api_key",
              required: true,
              display_name: "API key",
              raw_value: "must-not-be-accepted",
            },
          },
          advertised_roles: [],
          default_recommended: false,
          digest: DIGEST,
        },
      ],
    };
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify(response), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(
      fetchActivatedSettingsCatalog({ fetchImpl }),
    ).rejects.toThrow("Core projection shape is invalid");
  });
});
