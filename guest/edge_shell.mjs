import { spawn } from "node:child_process";
import { readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

// The one-use handoff stays in the local process pipe. The receipt has only
// allowlisted status codes and booleans from a clean browser profile.
const raw = [];
for await (const chunk of process.stdin) raw.push(chunk);
const { browser, directory, launch, origin, headless } = JSON.parse(Buffer.concat(raw));
if (new URL(launch).origin !== origin || !new URL(launch).hash || new URL(origin).hostname !== "127.0.0.1") {
  throw new Error("Unrecognised private Shell origin.");
}
const args = ["--user-data-dir=" + directory, "--remote-debugging-address=127.0.0.1",
  "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-sync",
  "--disable-background-networking", "--disable-extensions", "about:blank"];
if (headless) args.unshift("--headless=new");
// This nonce-free port-discovery file belongs to our isolated profile. Its
// contents can survive Browser.close; the next process writes its own endpoint.
await rm(join(directory,"DevToolsActivePort"),{force:true});
const edge = spawn(browser, args, { stdio: "ignore", windowsHide: Boolean(headless) });
let channel;
let sequence = 0;
const pending = new Map();
const seen = new Map();
const admitted = new Set(["/api/v1/shell/authority-handoff", "/api/v1/shell/presenter-sessions"]);
let stage="startup";
function command(method, params = {}) {
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => { pending.delete(id); reject(new Error("Edge command timeout.")); }, 15000);
    pending.set(id, row => {
      clearTimeout(timeout);
      if (row.error) reject(new Error("Edge declined its local test command."));
      else resolve(row.result);
    });
    channel.send(JSON.stringify({id, method, params}));
  });
}
try {
  let port;
  for (let i=0; i<180 && !port; ++i) {
    if (edge.exitCode !== null) throw new Error("The private Edge process exited early.");
    const text = await readFile(join(directory,"DevToolsActivePort"),"utf8").catch(()=>"");
    const n = Number(text.split(/\r?\n/)[0]);
    if (n > 0 && n < 65536) port=n;
    else await delay(250);
  }
  if (!port) throw new Error("The private Edge debug endpoint did not start.");
  stage="discovery";
  const pages = await fetch("http://127.0.0.1:"+port+"/json/list").then(response=>response.json());
  const page = pages.find(row=>row.type==="page" && row.url==="about:blank");
  if (!page || new URL(page.webSocketDebuggerUrl).hostname!=="127.0.0.1") throw new Error("Missing blank Edge target.");
  channel = new WebSocket(page.webSocketDebuggerUrl);
  stage="channel";
  await new Promise((resolve,reject)=>{channel.onopen=resolve;channel.onerror=()=>reject(new Error("Private WebSocket unavailable."));});
  channel.onmessage = ({data}) => {
    const row=JSON.parse(data);
    if (row.id && pending.has(row.id)) { const finish=pending.get(row.id);pending.delete(row.id);finish(row); }
    if (row.method==="Network.responseReceived") {
      const answer=row.params.response;
      const u=new URL(answer.url);
      if (u.origin===origin && admitted.has(u.pathname)) seen.set(u.pathname,answer.status);
    }
  };
  await command("Network.enable");
  stage="navigate";
  await command("Page.navigate",{url:launch});
  let status;
  stage="observe";
  for (let i=0;i<240;++i) {
    try {
      const current=await command("Runtime.evaluate",{expression:`({
        mounted: !!document.querySelector("#root")?.childElementCount,
        controls: document.querySelectorAll("#root button, #root [role=button]").length,
        title: document.title==="branespace.ai", fragmentCleared: location.hash==="",
        correctOrigin: location.origin===${JSON.stringify(origin)}
      })`,returnByValue:true});
      status=current.result?.value;
      if (status?.mounted && status.controls>0 && status.title && status.fragmentCleared && status.correctOrigin
          && [...admitted].every(path=>seen.get(path)>=200 && seen.get(path)<300)) break;
    } catch {}
    await delay(250);
  }
  const receipt={ mounted:status?.mounted===true, controls:status?.controls||0, title:status?.title===true,
    fragmentCleared:status?.fragmentCleared===true, correctOrigin:status?.correctOrigin===true,
    paired:[...admitted].every(path=>seen.get(path)>=200 && seen.get(path)<300), responses:Object.fromEntries(seen)};
  console.log(JSON.stringify(receipt));
  if (!receipt.mounted || !receipt.title || !receipt.controls || !receipt.fragmentCleared || !receipt.correctOrigin || !receipt.paired) process.exitCode=1;
} catch (error) {
  console.error("Private browser stage "+stage+" failed.");
  process.exitCode=1;
} finally {
  try { if (channel?.readyState===WebSocket.OPEN) await command("Browser.close"); } catch {}
  channel?.close();
  if (edge.exitCode===null) {
    const done = await Promise.race([new Promise(resolve=>edge.once("exit",()=>resolve(true))), delay(4000).then(()=>false)]);
    if (!done) edge.kill();
  }
}
