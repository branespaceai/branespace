// @vitest-environment node
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { MessageChannel } from "node:worker_threads";
import { JSDOM } from "jsdom";
import { expect, test } from "vitest";

const host = readFileSync("public/plugin-view-host.html", "utf8");
const hostProtocol = "branespace.sandbox_view.host.v1";
const challenge = "c".repeat(32);
const nonce = "n".repeat(32);

test.each([1, 2, 3, 4, 7])("opens a v%i view when the browser rejects a parent WindowProxy in MessageEventInit", async (version) => {
  const dom = new JSDOM(host, { url: "http://127.0.0.1:4173/plugin-view-host.html", runScripts: "outside-only" });
  const { window } = dom;
  const control = new MessageChannel();
  const application = new MessageChannel();
  const protocol = `branespace.sandbox_view.bridge.v${version}`;
  try {
    const NativeMessageEvent = window.MessageEvent;
    class FrameMessageEvent extends NativeMessageEvent {
      constructor(type: string, init?: MessageEventInit) {
        if (init?.source === window.parent) throw new TypeError("Parent WindowProxy cannot be converted.");
        super(type, init);
      }
    }
    Object.defineProperty(window, "MessageEvent", { value: FrameMessageEvent });
    Object.defineProperty(window, "TextDecoder", { value: TextDecoder });
    window.eval(window.document.querySelector("script")!.textContent!);
    const challengeEvent = (origin: string) => new NativeMessageEvent("message", {
      origin, source: window.parent as unknown as Window, ports: [control.port2 as unknown as MessagePort],
      data: { protocol: hostProtocol, kind: "challenge", challenge },
    });
    // The browser supplies the original challenge event, including its source.
    window.dispatchEvent(challengeEvent("https://another.example"));
    expect(control.port2.onmessage).toBeNull();
    const ready = once(control.port1, "message");
    window.dispatchEvent(challengeEvent(window.location.origin));
    expect((await ready)[0]).toEqual({ protocol: hostProtocol, kind: "ready", challenge });

    const installed = once(control.port1, "message");
    const initialized = once(application.port1, "message");
    const plugin = version === 7 ? "void window.braneView.ready;" : `
      window.addEventListener("message", function (event) {
        event.ports[0].postMessage({
          data: event.data, parent: event.source === window.parent, origin: event.origin,
          ports: event.ports.length, trusted: event.isTrusted
        });
      }, { once: true });
    `;
    control.port1.postMessage({
      protocol: hostProtocol, kind: "install", challenge, mount_nonce: nonce, view_type_id: "fixture.view.v1",
      script_bytes_base64: Buffer.from(plugin).toString("base64"),
      ...(version === 1 ? {} : { application_protocol: protocol }),
    }, [application.port2]);
    expect((await installed)[0]).toEqual({ protocol: hostProtocol, kind: "installed", challenge });
    if (version === 7) {
      expect((await initialized)[0]).toEqual({ protocol, kind: "ready", mount_nonce: nonce });
    } else {
      expect((await initialized)[0]).toEqual({
        data: { protocol, kind: "initialize", view_type_id: "fixture.view.v1", mount_nonce: nonce },
        parent: true, origin: window.location.origin, ports: 1, trusted: false,
      });
    }
  } finally {
    application.port1.close();
    application.port2.close();
    control.port1.close();
    control.port2.close();
    window.close();
  }
});
