// End-to-end run of the whole stack in a real (headless) browser. Started by scripts/e2e.sh,
// which brings the stack up with demo data, login on and a test admin. Needs no internet:
// the browser only talks to the local stack.
//
//   BASE           http://localhost:18081
//   E2E_USER       the test admin's name
//   PASSWORD_FILE  file with the test admin's password (never on the command line)
//   OUT            folder for screenshots (uploaded as a CI artifact)
//   CHROME_PATH    Chrome or Edge to drive (found automatically on Linux, Windows and macOS)
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import puppeteer from "puppeteer-core";

const BASE = process.env.BASE ?? "http://localhost:18081";
const USER = process.env.E2E_USER ?? "e2e-admin";
const PASSWORD = readFileSync(process.env.PASSWORD_FILE, "utf8").trim();
const OUT = process.env.OUT ?? "out";
mkdirSync(OUT, { recursive: true });

const CHROME =
  process.env.CHROME_PATH ??
  [
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ].find(existsSync);
if (!CHROME) throw new Error("No Chrome or Edge found: set CHROME_PATH");

const results = [];
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`ok    ${name}`);
  } catch (e) {
    results.push({ name, ok: false, error: e.message });
    console.log(`FAIL  ${name}: ${e.message}`);
  }
}

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
  args: process.env.CI ? ["--no-sandbox"] : [],
  defaultViewport: { width: 1440, height: 900 },
});
const page = await browser.newPage();
const problems = [];
page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
page.on("response", (r) => {
  if (r.status() >= 500) problems.push(`${r.status()} from ${r.url()}`);
});

const settle = async (ms = 800) => {
  await page.waitForNetworkIdle({ idleTime: 400, timeout: 20000 }).catch(() => {});
  await new Promise((r) => setTimeout(r, ms));
};
const seeText = (text, timeout = 20000) =>
  page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, text);
const shot = (name) => page.screenshot({ path: `${OUT}/${name}.png` });
const open = async (hash) => {
  await page.goto(`${BASE}/#${hash}`, { waitUntil: "domcontentloaded" });
  await settle();
};
// Fill a React-controlled field inside a form found by its accessible name.
const fill = (form, label, value) =>
  page.evaluate(
    (form, label, value) => {
      const f = document.querySelector(`form[aria-label="${form}"]`);
      const l = [...f.querySelectorAll("label")].find((x) => x.textContent.trim().startsWith(label));
      const input = l.querySelector("input, select, textarea");
      const proto = Object.getPrototypeOf(input);
      Object.getOwnPropertyDescriptor(proto, "value").set.call(input, value);
      input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    },
    form,
    label,
    value,
  );
const click = (text, within = "body") =>
  page.evaluate(
    (text, within) => {
      const root = document.querySelector(within);
      const b = [...root.querySelectorAll("button, [role=tab]")].find((x) => x.textContent.trim() === text);
      if (!b) throw new Error(`no button "${text}"`);
      b.click();
    },
    text,
    within,
  );

await page.goto(BASE, { waitUntil: "domcontentloaded" });
await page.evaluate(() => {
  localStorage.setItem("lang", "en");
  localStorage.setItem("monicomm.theme", "light");
});

await check("login page, then sign in as the test admin", async () => {
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector('input[autocomplete="username"]', { timeout: 30000 });
  await shot("01-login");
  await page.type('input[autocomplete="username"]', USER);
  await page.type('input[type="password"]', PASSWORD);
  await page.keyboard.press("Enter");
  await page.waitForSelector(".sidenav", { timeout: 20000 });
  await seeText(USER); // the account at the bottom of the side menu
});

for (const [hash, name, text] of [
  ["dashboard", "02-dashboard", "Total devices"],
  ["mapper", "03-mapper", "devices ·"],
  ["analyzer", "04-analyzer", "Plan a change"],
  ["investigator", "05-investigator", "Incident Investigator"],
  ["chat", "06-chat-ai", "Chat AI"],
  ["pcap", "07-catchup", "Catchup"],
]) {
  await check(`${hash} page shows "${text}"`, async () => {
    await open(hash);
    await seeText(text);
    await shot(name);
  });
}

let collectorToken = "";
await check("Admin > Data sources: add a collector, its token is shown once", async () => {
  await open("admin");
  await click("Data sources");
  await settle();
  const form = "Add a collector";
  await fill(form, "Collector ID", "e2e-snmp-01");
  await fill(form, "Name", "E2E SNMP collector");
  await click("Add", `form[aria-label="${form}"]`);
  await page.waitForSelector(".admin__token code", { timeout: 15000 });
  collectorToken = await page.$eval(".admin__token code", (c) => c.textContent.trim());
  if (collectorToken.length < 20) throw new Error("no token shown");
  await click("I saved it");
});

await check("Admin > Data sources: add a device polled by that collector", async () => {
  await settle();
  const form = "Add a device";
  await fill(form, "Name", "e2e-core-sw");
  await fill(form, "IP address", "10.99.0.1");
  await fill(form, "Polled by", "e2e-snmp-01");
  await fill(form, "Credential profile", "snmp_ro");
  await click("Add", `form[aria-label="${form}"]`);
  await seeText("Saved.");
  await seeText("10.99.0.1");
  await shot("08-admin-data-sources");
});

await check("the collector pulls only its devices with its token", async () => {
  const res = await page.evaluate(async (token) => {
    const get = (auth) =>
      fetch("/api/v1/collectors/targets", { credentials: "omit", headers: auth ? { Authorization: `Bearer ${auth}` } : {} });
    const ok = await get(token);
    return { status: ok.status, body: await ok.text(), anonymous: (await get("")).status };
  }, collectorToken);
  if (res.status !== 200 || !res.body.includes("e2e-core-sw,10.99.0.1")) throw new Error(JSON.stringify(res));
  if (res.anonymous !== 401) throw new Error(`no token gave ${res.anonymous}`);
});

let mcpToken = "";
await check("Admin > MCP: make an access token for Monicomm's MCP server", async () => {
  await click("MCP");
  await settle();
  await fill("Make a token", "Who is it for", "e2e client");
  await click("Make a token", 'form[aria-label="Make a token"]');
  await page.waitForSelector(".admin__token code", { timeout: 15000 });
  mcpToken = await page.$eval(".admin__token code", (c) => c.textContent.trim());
  await shot("09-admin-mcp");
});

await check("Monicomm's MCP server answers with the token, and only with it", async () => {
  const res = await page.evaluate(async (token) => {
    const call = (auth) =>
      fetch("/api/v1/mcp/", {
        method: "POST",
        credentials: "omit",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
          "MCP-Protocol-Version": "2025-06-18",
          ...(auth ? { Authorization: `Bearer ${auth}` } : {}),
        },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }),
      });
    const ok = await call(token);
    const body = await ok.json();
    return {
      status: ok.status,
      tools: (body.result?.tools ?? []).filter((t) => t.annotations?.readOnlyHint).length,
      anonymous: (await call("")).status,
    };
  }, mcpToken);
  if (res.status !== 200 || res.tools !== 6 || res.anonymous !== 401) throw new Error(JSON.stringify(res));
});

await check("Dashboard > Dashboards: build a dashboard, save it, reopen it", async () => {
  await open("dashboard/boards");
  await click("New dashboard");
  await page.waitForSelector(".board-template", { timeout: 15000 }); // blank or a starter template
  await page.evaluate(() =>
    [...document.querySelectorAll(".board-template")]
      .find((b) => b.textContent.startsWith("Blank dashboard"))
      .click(),
  );
  await seeText("This dashboard has no panels yet");
  const url = page.url();
  await click("Add panel");
  await page.waitForSelector("dialog.board-editor[open]", { timeout: 15000 });
  await page.evaluate(() => {
    const dialog = document.querySelector("dialog.board-editor");
    const l = [...dialog.querySelectorAll("label")].find((x) => x.textContent.trim().startsWith("Title"));
    const input = l.querySelector("input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "E2E CPU");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.waitForSelector("dialog.board-editor canvas", { timeout: 20000 }); // the live preview drew
  await click("Apply", "dialog.board-editor");
  await click("Save");
  await seeText("Dashboard saved");
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await settle();
  await page.waitForSelector('section.board-panel[aria-label="E2E CPU"] canvas', { timeout: 20000 });
  await shot("10-dashboards");
});

await check("no page errors and no server errors", async () => {
  if (problems.length) throw new Error(problems.join("; "));
});

await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length} passed, ${failed.length} failed. Screenshots: ${OUT}`);
process.exit(failed.length ? 1 : 0);
