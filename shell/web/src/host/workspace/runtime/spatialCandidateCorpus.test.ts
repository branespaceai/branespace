import { describe, expect, test, vi } from "vitest";

import { SpatialCandidateCorpusMonitor } from "./spatialCandidateCorpus";

describe("bounded spatial candidate corpus monitor", () => {
  test("emits only advancement and canonical availability transitions", () => {
    const monitor = new SpatialCandidateCorpusMonitor();
    const observe = vi.fn();
    const subscription = monitor.subscribe(observe);

    monitor.observeRevision(10);
    monitor.observeRevision(10);
    expect(observe).not.toHaveBeenCalled();

    monitor.observeRevision(11);
    expect(observe).toHaveBeenLastCalledWith("changed");

    monitor.markUnavailable();
    monitor.markUnavailable();
    expect(observe).toHaveBeenLastCalledWith("unavailable");
    expect(observe).toHaveBeenCalledTimes(2);

    monitor.observeRevision(11);
    expect(observe).toHaveBeenLastCalledWith("recovered");
    expect(observe).toHaveBeenCalledTimes(3);

    subscription.dispose();
    monitor.invalidate();
    expect(observe).toHaveBeenCalledTimes(3);
  });

  test("immediately degrades subscribers joining during a read failure", () => {
    const monitor = new SpatialCandidateCorpusMonitor();
    monitor.markUnavailable();
    const observe = vi.fn();

    monitor.subscribe(observe);

    expect(observe).toHaveBeenCalledOnce();
    expect(observe).toHaveBeenCalledWith("unavailable");
  });

  test("rejects malformed or regressing revision observations", () => {
    const monitor = new SpatialCandidateCorpusMonitor();
    expect(() => monitor.observeRevision(-1)).toThrow(/revision is invalid/i);
    expect(() => monitor.observeRevision(1.5)).toThrow(/revision is invalid/i);
    monitor.observeRevision(4);
    expect(() => monitor.observeRevision(3)).toThrow(/moved backwards/i);
  });
});
