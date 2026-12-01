import { captureAndScrubLaunchFragment, captureAndScrubStorageSetupFragment, captureAndScrubUpdateRecoveryFragment } from "./launchFragment";

const setup = window.location.pathname === "/storage-setup";
const recovery = window.location.pathname === "/plugin-update-recovery";
const recoveryLaunch = recovery ? captureAndScrubUpdateRecoveryFragment(window.location, window.history, document.title) : undefined;
const launch = setup || recovery ? undefined : captureAndScrubLaunchFragment(window.location, window.history, document.title);
const setupLaunch = setup ? captureAndScrubStorageSetupFragment(window.location, window.history, document.title) : undefined;

// An already-open document keeps its current authority when a link changes its fragment.
window.addEventListener("hashchange", () => {
  const { origin, pathname, search } = window.location;
  window.history.replaceState(window.history.state, document.title, origin + pathname + search);
});

const root = document.getElementById("root");
if (root instanceof HTMLElement) {
  const shellRoot = document.createElement("div");
  shellRoot.className = "shell-root shell-root--product";
  const shellMain = document.createElement("main");
  shellMain.className = "shell-main";
  const workspace = document.createElement("section");
  workspace.className = "workspace-empty";
  workspace.setAttribute("aria-busy", "true");
  const indicator = document.createElement("div");
  indicator.className =
    "ui-loading-indicator ui-loading-indicator--linear workspace-empty__loading";
  indicator.dataset.shellBootstrapLoading = "";
  indicator.setAttribute("role", "status");
  indicator.setAttribute("aria-live", "polite");
  indicator.setAttribute("aria-atomic", "true");
  const graphic = document.createElement("span");
  graphic.className = "ui-loading-indicator__graphic";
  graphic.setAttribute("aria-hidden", "true");
  const bar = document.createElement("span");
  bar.className = "ui-loading-indicator__bar";
  graphic.append(bar);
  const label = document.createElement("span");
  label.className = "ui-loading-indicator__label";
  label.textContent = "Opening your local Branespace…";
  indicator.append(graphic, label);
  workspace.append(indicator);
  shellMain.append(workspace);
  shellRoot.append(shellMain);
  root.replaceChildren(shellRoot);
}

if (recoveryLaunch) void import("../host/system/plugins/recovery/UpdateRecovery").then(({ startUpdateRecovery }) => startUpdateRecovery(recoveryLaunch));
else if (setupLaunch) void import("./storageSetupBootstrap").then(({ startStorageSetup }) => startStorageSetup(setupLaunch));
else if (launch) void import("./startShell").then(({ startShell }) => startShell(launch));
