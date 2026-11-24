import { expect, test, vi } from "vitest";
import { createWorkspaceAlerts } from "./workspaceAlerts";
import { emptySession } from "../../modules/agentic/interactionFixtures/sessions.test.fixture";

function fixture() {
  const desktop = { show: vi.fn(), close: vi.fn() }, open = vi.fn();
  const alerts = createWorkspaceAlerts({ desktop: () => desktop, open });
  return { alerts, desktop, open };
}
const base = emptySession().summary;
const running = { ...base, revision: 2, activeTurnId: "turn", activeTurnState: "running" as const,
  latestTurnId: "turn", latestTurnState: "running" as const };

test("an accepted turn arms outcome observation before the summary revision catches up", () => {
  const { alerts, desktop } = fixture();
  alerts.summary("live", base);
  alerts.summary("live", { ...running, revision: base.revision });
  alerts.summary("live", { ...running, revision: 3, activeTurnId: null, activeTurnState: null, latestTurnState: "failed" });
  expect(desktop.show).toHaveBeenCalledOnce();
});

test("a successful reply closes its approval alert and stays quiet", () => {
  const { alerts, desktop } = fixture();
  const completed = { ...running, revision: 3, activeTurnId: null, activeTurnState: null, latestTurnState: "completed" as const };
  alerts.summary("history", completed);
  alerts.summary("live", running);
  alerts.approval("live", true);
  alerts.summary("live", completed);
  alerts.summary("live", { ...completed, revision: 4 });
  expect(desktop.show).toHaveBeenCalledExactlyOnceWith("live:approval", "approval", expect.any(Function));
  expect(desktop.close).toHaveBeenCalledWith("live:approval");
});

test("approval waits deduplicate repeats and rearm after resolution", () => {
  const { alerts, desktop, open } = fixture();
  alerts.approval("one", true); alerts.approval("one", true); alerts.approval("two", true);
  expect(desktop.show).toHaveBeenCalledTimes(2); expect(open).not.toHaveBeenCalled();
  desktop.show.mock.calls[0]![2](); expect(open).toHaveBeenCalledWith("one");
  alerts.approval("one", false); expect(desktop.close).toHaveBeenCalledWith("one:approval");
  alerts.approval("one", true); expect(desktop.show).toHaveBeenCalledTimes(3);
  alerts.retain(new Set(["two"])); expect(desktop.close).toHaveBeenCalledWith("one:approval");
  alerts.dispose(); alerts.approval("three", true); expect(desktop.show).toHaveBeenCalledTimes(3);
});

test.each(["failed", "cancelled", "outcome_unknown"] as const)("notifies only an observed %s transition, never historical or stale state", state => {
  const { alerts, desktop } = fixture();
  const terminal = { ...running, revision: 3, activeTurnId: null, activeTurnState: null, latestTurnState: state };
  alerts.summary("history", terminal); expect(desktop.show).not.toHaveBeenCalled();
  alerts.summary("live", running);
  alerts.summary("live", { ...terminal, revision: 1 }); expect(desktop.show).not.toHaveBeenCalled();
  alerts.summary("live", terminal); alerts.summary("live", terminal);
  alerts.summary("live", { ...terminal, revision: 4, title: "Private generated title" });
  expect(desktop.show).toHaveBeenCalledOnce();
  expect(desktop.show.mock.calls[0]!.slice(0, 2)).toEqual(["live:terminal", state]);
  expect(desktop.close).toHaveBeenCalledWith("live:approval");
  alerts.retain(new Set()); expect(desktop.close).toHaveBeenCalledWith("live:terminal");
});
