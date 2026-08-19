import { captureAndScrubLaunchFragment } from "./bootstrap/launchFragment";

const launch = captureAndScrubLaunchFragment(
  window.location,
  window.history,
  document.title,
);

void import("./bootstrap/startShell").then(({ startShell }) => startShell(launch));
