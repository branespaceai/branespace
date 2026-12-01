import { describe, expect, test, vi } from "vitest";

import {
  captureAndScrubLaunchFragment,
  captureAndScrubStorageSetupFragment,
  type CapturedLaunchFragment,
} from "./launchFragment";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";

test("an existing Shell document discards later fragments and preserves its selected session", async () => {
  const selected = "/?session=a31f7c20-ea00-4f82-a12b-fdfc6068034b";
  const startShell = vi.fn();
  const fetch = vi.fn();
  vi.doMock("./startShell", () => ({ startShell }));
  vi.stubGlobal("fetch", fetch);
  window.history.replaceState(null, "", selected);
  try {
    await import("./main");
    await vi.waitFor(() => expect(startShell).toHaveBeenCalledOnce());
    for (const anchor of ["first-marker", "second-marker"]) {
      const changed = new Promise<void>((resolve) => {
        window.addEventListener("hashchange", () => resolve(), { once: true });
      });
      window.location.hash = anchor;
      const state = window.history.state;
      await changed;
      expect(window.location.hash).toBe("");
      expect(window.location.pathname + window.location.search).toBe(selected);
      expect(window.history.state).toEqual(state);
    }
    expect(startShell).toHaveBeenCalledOnce();
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
    vi.doUnmock("./startShell");
    window.history.replaceState(null, "", "/");
  }
});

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
