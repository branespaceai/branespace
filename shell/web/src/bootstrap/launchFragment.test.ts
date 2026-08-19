import { describe, expect, test, vi } from "vitest";

import {
  captureAndScrubLaunchFragment,
  type CapturedLaunchFragment,
} from "./launchFragment";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";

describe("Web Shell launch fragment custody", () => {
  test("scrubs an exact dual handoff synchronously and consumes it once", () => {
    const replaceState = vi.fn();
    const captured = capture(
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_presenter_handoff=${PRESENTER_HANDOFF}`,
      replaceState,
    );

    expect(replaceState).toHaveBeenCalledOnce();
    expect(replaceState).toHaveBeenCalledWith(
      { navigation: 1 },
      "Branespace",
      "/shell?view=system",
    );
    expect(captured.state).toBe("captured");
    if (captured.state !== "captured") {
      throw new Error("expected captured launch");
    }
    expect(captured.consume()).toEqual({
      commandHandoff: COMMAND_HANDOFF,
      presenterHandoff: PRESENTER_HANDOFF,
    });
    expect(captured.consume()).toBeUndefined();
  });

  test("accepts only the two exact raw keys in either order", () => {
    expect(
      capture(
        `#branespace_presenter_handoff=${PRESENTER_HANDOFF}&branespace_handoff=${COMMAND_HANDOFF}`,
      ).state,
    ).toBe("captured");

    for (const fragment of [
      `#branespace_handoff=${COMMAND_HANDOFF}`,
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_handoff=${PRESENTER_HANDOFF}`,
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_presenter_handoff=${PRESENTER_HANDOFF}&extra=1`,
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_presenter_handoff=%41`,
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_presenter_handoff=${COMMAND_HANDOFF}`,
      `#branespace_handoff=${"B".repeat(43)}&branespace_presenter_handoff=${PRESENTER_HANDOFF}`,
    ]) {
      const replaceState = vi.fn();
      expect(capture(fragment, replaceState).state).toBe("invalid");
      expect(replaceState).toHaveBeenCalledOnce();
    }
  });

  test("does not rewrite history when no fragment exists", () => {
    const replaceState = vi.fn();
    expect(capture("", replaceState)).toEqual({ state: "absent" });
    expect(replaceState).not.toHaveBeenCalled();
  });
});

function capture(
  hash: string,
  replaceState = vi.fn(),
): CapturedLaunchFragment {
  return captureAndScrubLaunchFragment(
    {
      hash,
      pathname: "/shell",
      search: "?view=system",
    } as Pick<Location, "hash" | "pathname" | "search">,
    {
      state: { navigation: 1 },
      replaceState,
    } as unknown as Pick<History, "replaceState" | "state">,
    "Branespace",
  );
}
