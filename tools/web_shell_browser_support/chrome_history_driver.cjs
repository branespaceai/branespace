"use strict";

// Private stdio bridge for the stock seven-turn attachment scenario.
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");

const input = readline.createInterface({ input: process.stdin, terminal: false })[Symbol.asyncIterator]();
const emit = (value) => process.stdout.write(JSON.stringify(value) + "\n");
const digest = (id) => "sha256:" + createHash("sha256").update(id).digest("hex");

let stage = "initialization";

async function main() {
  const { control, executable, origin, files } = JSON.parse((await input.next()).value);
  if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(origin)) throw Error("origin");
  const { chromium } = require(control);
  stage = "launch";
  const browser = await chromium.launch({
    executablePath: executable,
    headless: true,
    args: [
      "--enable-automation", "--use-mock-keychain", "--password-store=basic", "--disable-sync",
      "--disable-background-networking", "--disable-component-update", "--no-first-run",
      "--no-default-browser-check", "--no-proxy-server",
      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ],
  });
  try {
    stage = "context";
    const context = await browser.newContext({
      viewport: { width: 1440, height: 1000 }, acceptDownloads: false,
    });
    const admitted = (url) => new URL(url).origin === origin;
    await context.route("**/*", (route) =>
      admitted(route.request().url()) ? route.continue() : route.abort());
    await context.routeWebSocket("**/*", (route) => route.close());
    if (context.pages().length !== 0) throw Error("existing target");
    const page = await context.newPage();
    stage = "target";
    const cdp = await context.newCDPSession(page);
    const { targetInfo } = await cdp.send("Target.getTargetInfo");
    stage = "command_line";
    const browserCdp = await browser.newBrowserCDPSession();
    const commandLine = await browserCdp.send("Browser.getBrowserCommandLine");
    const profile = commandLine.arguments.filter((arg) => arg.startsWith("--user-data-dir="));
    stage = "profile_path";
    if (profile.length !== 1 || path.dirname(fs.realpathSync(profile[0].slice("--user-data-dir=".length))) !== process.env.TMPDIR)
      throw Error("profile");
    stage = "browser_flags";
    if (!commandLine.arguments.some((arg) => /^--headless(?:=|$)/.test(arg)) ||
        !commandLine.arguments.includes("--use-mock-keychain") ||
        !commandLine.arguments.includes("--password-store=basic")) throw Error("flags");
    stage = "context_identity";
    if (targetInfo.type !== "page" || !targetInfo.browserContextId || !targetInfo.targetId ||
        targetInfo.browserContextId === targetInfo.targetId) throw Error("target");
    stage = "process_identity";
    const { processInfo } = await browserCdp.send("SystemInfo.getProcessInfo");
    const parents = processInfo.filter((process) => process.type === "browser");
    if (parents.length !== 1 || !Number.isSafeInteger(parents[0].id) || parents[0].id <= 1)
      throw Error("process custody");
    const reduced = await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches);
    stage = "control";
    emit({ ok: true, out: {
      owned_browser_pid: parents[0].id, version: browser.version(), browser_context_id_sha256: digest(targetInfo.browserContextId),
      target_id_sha256: digest(targetInfo.targetId), fresh_context: true, reduced_motion: reduced,
    }});
    const handles = new Map();
    let nextHandle = 0;
    let selected = 0;
    let navigation = 0;
    const save = (handle) => {
      if (!handle) return null;
      const number = ++nextHandle;
      handles.set(number, handle);
      return number;
    };
    const resolveArgs = (args) => args.map((item) =>
      item && typeof item === "object" && "element" in item ? handles.get(item.element) : item);
    for await (const line of { [Symbol.asyncIterator]: () => input }) {
      const [command, ...args] = JSON.parse(line);
      try {
        if (context.pages().length !== 1) throw Error("foreign target");
        let out = null;
        switch (command) {
          case "quit":
            emit({ ok: true, out: null });
            return;
          case "navigate": {
            const url = new URL(args[0]);
            if (!admitted(url) || navigation > 1 ||
                (navigation === 0 && url.href !== origin + "/missing.js?acceptance-preflight=1") ||
                (navigation === 1 && (url.pathname !== "/" || !url.hash))) throw Error("navigation");
            navigation++;
            await page.goto(url.href, { waitUntil: "domcontentloaded", timeout: 12000 });
            break;
          }
          case "current_url": {
            const url = new URL(page.url());
            if (!admitted(url) || url.hash) throw Error("unexpected browser URL");
            out = url.href;
            break;
          }
          case "refresh":
            if (!admitted(page.url()) || navigation !== 2) throw Error("unexpected reload");
            await page.reload({ waitUntil: "load", timeout: 12000 });
            break;
          case "find_css":
            out = save(await page.$(args[0]));
            break;
          case "find_css_all":
            out = (await page.$$(args[0])).map(save);
            break;
          case "element_text":
            out = await handles.get(args[0]).innerText();
            break;
          case "element_attribute":
            out = await handles.get(args[0]).getAttribute(args[1]);
            break;
          case "element_property":
            out = await handles.get(args[0]).evaluate((el, name) => el[name] ?? null, args[1]);
            break;
          case "click":
            await handles.get(args[0]).click({ timeout: 5000 });
            break;
          case "send_keys": {
            const el = handles.get(args[0]);
            if (selected >= files.length || args[1] !== files[selected] ||
                fs.realpathSync(args[1]) !== args[1] ||
                !await el.evaluate((e) => e instanceof HTMLInputElement && e.type === "file"))
              throw Error("unexpected selection");
            selected++;
            await el.setInputFiles(args[1], { timeout: 5000 });
            break;
          }
          case "file_input_selection_count":
            out = selected;
            break;
          case "execute_script":
          case "execute_async_script": {
            // The producer sends only the original, fixed Shell projection/custody programs.
            const argument = [args[0], resolveArgs(args[1])];
            const result = command === "execute_script"
              ? await page.evaluateHandle(([body, values]) => new Function(body)(...values), argument)
              : await page.evaluateHandle(([body, values]) =>
                  new Promise((resolve) => new Function(body)(...values, resolve)), argument);
            const el = result.asElement();
            if (el) out = { element: save(el) };
            else {
              out = await result.jsonValue();
              await result.dispose();
            }
            break;
          }
          default:
            throw Error("unknown operation");
        }
        emit({ ok: true, out });
      } catch {
        // A failed effect is never repeated. Close the private browser without logging its inputs.
        emit({ ok: false });
        return;
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch(() => {
  emit({ ok: false, stage });
  process.exitCode = 1;
}).finally(() => process.stdin.destroy());
