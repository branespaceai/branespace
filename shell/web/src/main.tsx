import { captureAndScrubLaunchFragment } from "./bootstrap/launchFragment";

const launch = captureAndScrubLaunchFragment(
  window.location,
  window.history,
  document.title,
);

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

void import("./bootstrap/startShell").then(({ startShell }) => startShell(launch));
