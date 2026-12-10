// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import { SemanticNavigationTargetBroker } from "./semanticNavigationTargetBroker";

const TARGET: SpatialSemanticNavigationTarget = {
  sessionId: "1aaaaaaa-0000-4000-8000-000000000001",
  turnId: "2aaaaaaa-0000-4000-8000-000000000002",
  messageBraneId: "3aaaaaaa-0000-4000-8000-000000000003",
};

describe("SemanticNavigationTargetBroker", () => {
  test("delivers one target published before a newly created view subscribes", async () => {
    const broker = new SemanticNavigationTargetBroker();
    const listener = vi.fn();

    broker.publish("view-1", TARGET);
    broker.subscribe("view-1", listener);
    await Promise.resolve();

    expect(listener).toHaveBeenCalledOnce();
    expect(listener).toHaveBeenCalledWith(TARGET);
  });

  test("does not deliver pending or future targets after disposal", async () => {
    const broker = new SemanticNavigationTargetBroker();
    const listener = vi.fn();

    broker.publish("view-1", TARGET);
    broker.dispose();
    broker.subscribe("view-1", listener);
    broker.publish("view-1", TARGET);
    await Promise.resolve();

    expect(listener).not.toHaveBeenCalled();
  });
});
