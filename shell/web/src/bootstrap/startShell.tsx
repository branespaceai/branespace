import { render } from "solid-js/web";

import type { CapturedLaunchFragment } from "./launchFragment";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import { App } from "../host/App";
import "../styles/tokens.css";
import "../styles/layout.css";
import "../styles/registry.css";

export async function startShell(launch: CapturedLaunchFragment): Promise<void> {
  const root = document.getElementById("root");

  if (!(root instanceof HTMLElement)) {
    throw new Error("branespace shell root element was not found.");
  }

  const bootstrapState = await bootstrapShellSession(launch);
  try {
    render(() => <App bootstrap={bootstrapState} />, root);
  } catch (error) {
    if (bootstrapState.state === "redeemed") {
      bootstrapState.session.invalidate();
    }
    throw error;
  }
}
