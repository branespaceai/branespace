// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../transport/apiClient";
import {
  createDomainRecordAuthorityOperations,
  parseDomainRecordAuthorityList,
} from "./domainRecordAuthorityClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const PLUGIN_ID = "ai.branespace.example.records";
const DIGEST = `sha256:${"a".repeat(64)}`;

describe("Domain-record authority trusted route bridge", () => {
  test("parses the bounded provider-neutral projection", async () => {
    const get = vi
      .fn<TrustedRouteClient["get"]>()
      .mockResolvedValue({ authorities: [projection()] });
    const operations = createDomainRecordAuthorityOperations({
      get,
    } as unknown as TrustedRouteClient);

    await expect(operations.listDomainRecordAuthorities()).resolves.toEqual({
      authorities: [
        expect.objectContaining({
          pluginId: PLUGIN_ID,
          selectedModeId: "local",
          settingsRevision: "revision-1",
          disclosureCodes: [
            "remote_canonical_ownership",
            "user_owned_remote_egress",
            "remote_record_mutation",
            "no_synchronization",
            "dataset_switch",
          ],
        }),
      ],
    });
    expect(get).toHaveBeenCalledWith("/api/v1/domain-record-authorities", {
      signal: undefined,
      maxResponseBytes: 524_288,
    });
  });

  test("accepts the valid local-only authority declaration shape", () => {
    const localOnly = projection();
    localOnly.modes = localOnly.modes.slice(0, 1);
    expect(
      parseDomainRecordAuthorityList({ authorities: [localOnly] }),
    ).toMatchObject({
      authorities: [{ selectedModeId: "local", modes: [{ kind: "core_local" }] }],
    });
  });

  test("accepts exactly one plugin-local mode and keeps the authority kind closed", () => {
    const pluginLocalOnly = {
      ...projection(),
      settings_revision: null,
      selected_mode_id: "plugin.local",
      modes: [{
        mode_id: "plugin.local",
        kind: "plugin_local_provider",
        selected: true,
        ready: false,
        blocker_codes: ["runtime_unavailable"],
      }],
    };
    expect(
      parseDomainRecordAuthorityList({ authorities: [pluginLocalOnly] }),
    ).toMatchObject({
      authorities: [{
        selectedModeId: "plugin.local",
        settingsRevision: null,
        modes: [{
          kind: "plugin_local_provider",
          ready: false,
          blockerCodes: ["runtime_unavailable"],
        }],
      }],
    });

    const unknownKind = structuredClone(pluginLocalOnly);
    unknownKind.modes[0]!.kind = "future_local_provider";
    expect(() =>
      parseDomainRecordAuthorityList({ authorities: [unknownKind] })
    ).toThrow("mode response is invalid");

    const competingLocalModes = projection();
    competingLocalModes.modes.splice(1, 0, pluginLocalOnly.modes[0]!);
    expect(() =>
      parseDomainRecordAuthorityList({ authorities: [competingLocalModes] })
    ).toThrow("mode projection is inconsistent");
  });

  test("sends exact consent and compare-and-swap state for an external selection", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValue(projection({ selected: "remote", revision: "revision-2" }));
    const operations = createDomainRecordAuthorityOperations({
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.selectExternalDomainRecordAuthority({
        pluginId: PLUGIN_ID,
        expectedSettingsRevision: "revision-1",
        modeId: "remote",
        authorizeExactScope: true,
      }),
    ).resolves.toMatchObject({
      pluginId: PLUGIN_ID,
      selectedModeId: "remote",
      settingsRevision: "revision-2",
    });
    expect(post).toHaveBeenCalledWith(
      `/api/v1/domain-record-authorities/${PLUGIN_ID}/select-external`,
      {
        body: {
          expected_settings_revision: "revision-1",
          mode_id: "remote",
          authorize_exact_scope: true,
        },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
  });

  test("sends only the compare-and-swap revision when selecting local authority", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValue(projection({ selected: "local", revision: "revision-3" }));
    const operations = createDomainRecordAuthorityOperations({
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.selectLocalDomainRecordAuthority({
        pluginId: PLUGIN_ID,
        expectedSettingsRevision: "revision-2",
      }),
    ).resolves.toMatchObject({ selectedModeId: "local" });
    expect(post).toHaveBeenCalledWith(
      `/api/v1/domain-record-authorities/${PLUGIN_ID}/select-local`,
      {
        body: { expected_settings_revision: "revision-2" },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
  });

  test("rejects incomplete disclosures and inconsistent readiness", () => {
    const missingDisclosure = projection();
    missingDisclosure.disclosure_codes = missingDisclosure.disclosure_codes.slice(1);
    expect(() =>
      parseDomainRecordAuthorityList({ authorities: [missingDisclosure] }),
    ).toThrow("Authority disclosure codes");

    const inconsistent = projection();
    inconsistent.modes[1]!.ready = true;
    expect(() =>
      parseDomainRecordAuthorityList({ authorities: [inconsistent] }),
    ).toThrow("readiness is inconsistent");
  });

  test("retains the content-free selected authority digest and rejects malformed values", () => {
    const expected = `sha256:${"a".repeat(64)}`;
    const value = { ...projection(), authority_scope_digest: expected };
    expect(parseDomainRecordAuthorityList({ authorities: [value] }).authorities[0])
      .toMatchObject({ authorityScopeDigest: expected });
    expect(() => parseDomainRecordAuthorityList({ authorities: [
      { ...value, authority_scope_digest: "invalid" },
    ] })).toThrow("Authority scope digest is invalid");
  });

  test("does not retry conflicts or unproven post-dispatch results", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockRejectedValueOnce(new ApiClientError("conflict", "http", 409))
      .mockResolvedValueOnce({ selected_mode_id: "remote" });
    const operations = createDomainRecordAuthorityOperations({
      post,
    } as unknown as TrustedRouteClient);
    const options = {
      pluginId: PLUGIN_ID,
      expectedSettingsRevision: "revision-1",
    } as const;

    await expect(
      operations.selectLocalDomainRecordAuthority(options),
    ).rejects.toMatchObject({ outcome: "conflict" });
    await expect(
      operations.selectLocalDomainRecordAuthority(options),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("refuses missing exact external consent before transport", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createDomainRecordAuthorityOperations({
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.selectExternalDomainRecordAuthority({
        pluginId: PLUGIN_ID,
        expectedSettingsRevision: "revision-1",
        modeId: "remote",
        authorizeExactScope: false as true,
      }),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(post).not.toHaveBeenCalled();
  });
});

function projection(options: {
  selected?: "local" | "remote";
  revision?: string;
} = {}) {
  const selected = options.selected ?? "local";
  return {
    plugin_id: PLUGIN_ID,
    plugin_version: "1.0.0",
    manifest_digest: DIGEST,
    settings_revision: options.revision ?? "revision-1",
    selected_mode_id: selected,
    record_type_ids: ["ai.branespace.example.record.v1"],
    disclosure_codes: [
      "remote_canonical_ownership",
      "user_owned_remote_egress",
      "remote_record_mutation",
      "no_synchronization",
      "dataset_switch",
    ],
    modes: [
      {
        mode_id: "local",
        kind: "core_local",
        selected: selected === "local",
        ready: true,
        blocker_codes: [],
      },
      {
        mode_id: "remote",
        kind: "external_provider",
        selected: selected === "remote",
        ready: selected === "remote",
        blocker_codes: selected === "remote" ? [] : ["authorization_required"],
      },
    ],
  };
}
