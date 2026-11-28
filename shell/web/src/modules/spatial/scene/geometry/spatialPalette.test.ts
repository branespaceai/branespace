import { afterEach, describe, expect, test } from "vitest";
import {
  DARK_SPATIAL_PALETTE,
  resolveSpatialPalette,
} from "./spatialPalette";

const CUSTOM_PROPERTIES = {
  "--spatial-card-surface": "#102030",
  "--spatial-card-text": "#f4fbff",
  "--spatial-card-muted": "rgb(130 150 160)",
  "--spatial-card-user": "#4d8ee8",
  "--spatial-card-assistant": "hsl(175 55% 48%)",
  "--spatial-card-neutral": "slategray",
  "--spatial-card-emphasis": "rgba(80, 220, 205, 0.92)",
  "--spatial-card-edge-muted": "rgb(70 98 108 / 60%)",
  "--spatial-hologram": "#5ad1ff",
  "--spatial-route-selected": "#ffe3a8",
  "--spatial-route-hover": "#02daf0",
} as const;

afterEach(() => {
  document.body.replaceChildren();
});

describe("resolveSpatialPalette", () => {
  test("uses the dark palette when theme tokens are absent", () => {
    const element = document.createElement("div");
    document.body.append(element);

    expect(resolveSpatialPalette(element)).toEqual(DARK_SPATIAL_PALETTE);
    expect(Object.isFrozen(DARK_SPATIAL_PALETTE)).toBe(true);
  });

  test("resolves all concrete theme colors from CSS custom properties", () => {
    const element = document.createElement("div");
    for (const [property, value] of Object.entries(CUSTOM_PROPERTIES)) {
      element.style.setProperty(property, value);
    }
    document.body.append(element);

    const palette = resolveSpatialPalette(element);

    expect(palette).toMatchObject({
      surface: CUSTOM_PROPERTIES["--spatial-card-surface"],
      text: CUSTOM_PROPERTIES["--spatial-card-text"],
      muted: CUSTOM_PROPERTIES["--spatial-card-muted"],
      user: CUSTOM_PROPERTIES["--spatial-card-user"],
      assistant: CUSTOM_PROPERTIES["--spatial-card-assistant"],
      neutral: CUSTOM_PROPERTIES["--spatial-card-neutral"],
      emphasis: CUSTOM_PROPERTIES["--spatial-card-emphasis"],
      edgeMuted: CUSTOM_PROPERTIES["--spatial-card-edge-muted"],
      hologram: CUSTOM_PROPERTIES["--spatial-hologram"],
      selected: CUSTOM_PROPERTIES["--spatial-route-selected"],
      hover: CUSTOM_PROPERTIES["--spatial-route-hover"],
    });
  });

  test("falls back independently for blank, invalid, and unresolved colors", () => {
    const element = document.createElement("div");
    element.style.setProperty("--spatial-card-surface", "var(--missing)");
    element.style.setProperty("--spatial-card-text", "not-a-color");
    element.style.setProperty("--spatial-card-muted", "currentColor");
    element.style.setProperty("--spatial-card-user", "inherit");
    element.style.setProperty("--spatial-card-assistant", "#32a8a0");
    element.style.setProperty("--spatial-hologram", "var(--br-missing)");
    document.body.append(element);

    const palette = resolveSpatialPalette(element);

    expect(palette.surface).toBe(DARK_SPATIAL_PALETTE.surface);
    expect(palette.text).toBe(DARK_SPATIAL_PALETTE.text);
    expect(palette.muted).toBe(DARK_SPATIAL_PALETTE.muted);
    expect(palette.user).toBe(DARK_SPATIAL_PALETTE.user);
    expect(palette.assistant).toBe("#32a8a0");
    expect(palette.neutral).toBe(DARK_SPATIAL_PALETTE.neutral);
    expect(palette.hologram).toBe(DARK_SPATIAL_PALETTE.hologram);
  });

  test("keeps an identical key for identical values and changes it with the palette", () => {
    const first = document.createElement("div");
    const second = document.createElement("div");
    for (const element of [first, second]) {
      element.style.setProperty("--spatial-card-surface", "#102030");
      document.body.append(element);
    }

    const firstPalette = resolveSpatialPalette(first);
    const secondPalette = resolveSpatialPalette(second);
    expect(secondPalette.key).toBe(firstPalette.key);

    second.style.setProperty("--spatial-route-selected", "#ffddaa");
    expect(resolveSpatialPalette(second).key).not.toBe(firstPalette.key);
  });
});
