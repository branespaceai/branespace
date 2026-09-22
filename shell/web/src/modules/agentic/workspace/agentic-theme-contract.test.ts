import { describe, expect, test } from "vitest";
import { feedbackNotice } from "../../../host/ui/feedbackNotice";
import { buildWorkspace } from "./view";
import { applyShellAppearance, appearanceDefaults } from "../../../host/appearance/appearance";

describe("conversation presentation state", () => {
  test.each(["working", "warning", "error"] as const)("%s preserves truthful live and historical feedback", state => {
    const live = feedbackNotice("Exact outcome from Core", state);
    expect(live.textContent).toContain("Exact outcome from Core");
    expect(live.dataset.tone).toBe(state === "working" ? "info" : state);
    expect(live.getAttribute("role")).toBe(state === "error" ? "alert" : "status");
    const historical = feedbackNotice("Prior outcome", state, "historical");
    expect(historical.getAttribute("role")).toBe("note");
    expect(historical.hasAttribute("aria-live")).toBe(false);
  });
  test("theme and density changes retain the current draft, view and disabled states", () => {
    const view = buildWorkspace("retained-view");
    document.body.append(view.root);
    view.goal.value = "Unsent draft";
    view.run.disabled = true;
    for (const skin of ["lunar", "pearl", "eclipse"] as const) {
      applyShellAppearance({...appearanceDefaults, skin, density: "comfortable"});
      expect(view.goal.value).toBe("Unsent draft");
      expect(view.run.disabled).toBe(true);
      expect(view.composer.querySelector("textarea")).toBe(view.goal);
      expect(document.documentElement.dataset.skin).toBe(skin);
    }
    view.root.remove();
  });
});
