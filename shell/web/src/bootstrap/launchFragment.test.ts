import { describe, expect, test, vi } from "vitest";

import {
  captureAndScrubLaunchFragment,
  captureAndScrubStorageSetupFragment,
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

describe("native storage setup fragment custody", () => {
  test("scrubs a setup grant and makes it consumable exactly once", () => {
    const replaceState = vi.fn();
    const value = captureAndScrubStorageSetupFragment(
      { hash: `#branespace_storage_setup=${COMMAND_HANDOFF}`, pathname: "/storage-setup", search: "" },
      { state: null, replaceState }, "Branespace",
    );
    expect(replaceState).toHaveBeenCalledExactlyOnceWith(null, "Branespace", "/storage-setup");
    expect(value.state).toBe("captured");
    if (value.state !== "captured") throw new Error("expected setup grant");
    expect(value.consume()).toBe(COMMAND_HANDOFF); expect(value.consume()).toBeUndefined();
    expect(capture(`#branespace_storage_setup=${COMMAND_HANDOFF}`).state).toBe("invalid");
  });
  test("rejects mixed, repeated, encoded, noncanonical and wrong-purpose grants after scrubbing", () => {
    for (const hash of [
      `#branespace_handoff=${COMMAND_HANDOFF}&branespace_presenter_handoff=${PRESENTER_HANDOFF}`,
      `#branespace_storage_setup=${COMMAND_HANDOFF}&branespace_storage_setup=${COMMAND_HANDOFF}`,
      `#branespace_storage_setup=${COMMAND_HANDOFF}&extra=1`,
      `#branespace_storage_setup=${"B".repeat(43)}`,
      "#branespace_storage_setup=%41", "#branespace_storage_setup=",
    ]) {
      const replaceState = vi.fn();
      expect(captureAndScrubStorageSetupFragment({ hash, pathname: "/storage-setup", search: "" }, { state: null, replaceState }, "Branespace").state).toBe("invalid");
      expect(replaceState).toHaveBeenCalledOnce();
    }
  });
  test("a bookmark has no setup authority and selectors cannot change the native launch target", () => {
    const replaceState = vi.fn();
    expect(captureAndScrubStorageSetupFragment({ hash: "", pathname: "/storage-setup", search: "" }, { state: null, replaceState }, "Branespace").state).toBe("absent");
    expect(replaceState).not.toHaveBeenCalled();
    for (const [pathname, search] of [["/", ""], ["/storage-setup", "?home=other"]]) {
      expect(captureAndScrubStorageSetupFragment({ hash: `#branespace_storage_setup=${COMMAND_HANDOFF}`, pathname: pathname!, search: search! }, { state: null, replaceState }, "Branespace").state).toBe("invalid");
    }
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
