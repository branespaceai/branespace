// @vitest-environment node
import { describe, expect, test } from "vitest";
import { annunciatorLamps, masterCaution, type SpatialAnnunciatorFacts } from "./annunciator";

const quiet: SpatialAnnunciatorFacts = {
  relevancePending: false,
  indexingAttention: false,
  permissionNeeded: false,
  sourceUnavailable: false,
  providerGrantMissing: false,
  turns: [],
};

describe("annunciator lamps", () => {
  test("stay off on a quiet view, light for work in progress, and go caution only for states that need a person", () => {
    const off = annunciatorLamps(quiet);
    expect(off.map((lamp) => lamp.id)).toEqual(["index", "grant", "source", "approval", "provider", "outcome"]);
    expect(off.every((lamp) => lamp.state === "off")).toBe(true);
    expect(masterCaution(off)).toBe(false);

    const pending = annunciatorLamps({ ...quiet, relevancePending: true });
    expect(pending[0]).toMatchObject({ id: "index", state: "lit" });
    expect(masterCaution(pending)).toBe(false);

    const busy = annunciatorLamps({
      ...quiet,
      relevancePending: true,
      indexingAttention: true,
      providerGrantMissing: true,
      sourceUnavailable: true,
      turns: [
        { state: "completed", awaitingApproval: false, providerFailureCode: "provider.timeout" },
        { state: "outcome_unknown", awaitingApproval: true, providerFailureCode: null },
      ],
    });
    expect(busy.map((lamp) => lamp.state)).toEqual(["caution", "caution", "caution", "caution", "off", "caution"]);
    expect(busy[5]?.reason).toContain("nothing was retried");
    expect(masterCaution(busy)).toBe(true);

    // Only the latest turn's provider failure counts; old failures do not linger.
    const latestFailed = annunciatorLamps({
      ...quiet,
      turns: [
        { state: "completed", awaitingApproval: false, providerFailureCode: null },
        { state: "failed", awaitingApproval: false, providerFailureCode: "provider.timeout" },
      ],
    });
    expect(latestFailed[4]).toMatchObject({ id: "provider", state: "caution" });
    expect(latestFailed[4]?.reason).toContain("provider.timeout");
  });
});
