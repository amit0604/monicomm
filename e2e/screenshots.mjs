// The README's screenshots (docs/screenshots/), taken from the same demo stack as the end-to-end test:
//
//   E2E_SCRIPT=screenshots.mjs E2E_OUT=docs/screenshots bash scripts/e2e.sh
//
// Same environment as run.mjs (BASE, E2E_USER, PASSWORD_FILE, OUT, CHROME_PATH), plus DEMO_PCAP. Demo data only: every
// device name starts with DEMO-. It fails on the first screen it can't reach, so a stale selector is noticed.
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

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
  args: process.env.CI ? ["--no-sandbox"] : [],
  defaultViewport: { width: 1440, height: 900 },
});
const page = await browser.newPage();

const settle = async (ms = 1200) => {
  await page.waitForNetworkIdle({ idleTime: 500, timeout: 20000 }).catch(() => {});
  await new Promise((r) => setTimeout(r, ms));
};
// On a timeout, keep what the page showed (failed-<text>.png) and its messages, to see why.
const seeText = (text, timeout = 20000) =>
  page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, text).catch(async (e) => {
    await page.screenshot({ path: `${OUT}/failed-${text.replace(/[^A-Za-z0-9]+/g, "_")}.png` });
    const notes = await page.$$eval("[role=status], [role=alert], .notice", (n) => n.map((x) => x.textContent));
    throw new Error(`"${text}" never showed (page messages: ${notes.join(" | ") || "none"}): ${e.message}`);
  });
const shot = async (name) => {
  await settle(600);
  await page.screenshot({ path: `${OUT}/${name}.png` });
  console.log(`shot  ${name}.png`);
};
const open = async (hash) => {
  await page.goto(`${BASE}/#${hash}`, { waitUntil: "domcontentloaded" });
  await settle();
};
const click = (text, within = "body") =>
  page.evaluate(
    (text, within) => {
      const root = document.querySelector(within);
      const b = [...root.querySelectorAll("button, [role=tab]")].find(
        (x) => x.textContent.trim() === text || x.getAttribute("aria-label") === text,
      );
      if (!b) throw new Error(`no button "${text}"`);
      b.click();
    },
    text,
    within,
  );
// Set a React-controlled field found by its label text, inside `within`. A select without `value` gets its
// first real option.
const fill = (within, label, value) =>
  page.evaluate(
    (within, label, value) => {
      const root = document.querySelector(within);
      if (!root) throw new Error(`no ${within}`);
      const l = [...root.querySelectorAll("label")].find((x) => x.textContent.trim().startsWith(label));
      if (!l) throw new Error(`no field "${label}" in ${within}`);
      const input = l.querySelector("input, select, textarea");
      if (input.tagName === "SELECT" && value === undefined)
        value = [...input.options].find((o) => o.value)?.value ?? "";
      const proto = Object.getPrototypeOf(input);
      Object.getOwnPropertyDescriptor(proto, "value").set.call(input, value);
      input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    },
    within,
    label,
    value,
  );
const theme = (name) =>
  page.evaluate((name) => localStorage.setItem("monicomm.theme", name), name);

// Login, in Hebrew
await page.goto(BASE, { waitUntil: "domcontentloaded" });
await page.evaluate(() => localStorage.setItem("lang", "he"));
await theme("light");
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForSelector('input[autocomplete="username"]', { timeout: 30000 });
await shot("login");
await page.type('input[autocomplete="username"]', USER);
await page.type('input[type="password"]', PASSWORD);
await page.keyboard.press("Enter");
await page.waitForSelector(".sidenav", { timeout: 20000 });
await page.evaluate(() => localStorage.setItem("lang", "en"));

// The modules
await open("dashboard");
await seeText("Total devices");
await shot("dashboard");

await open("mapper");
await seeText("devices ·");
await shot("mapper");

await open("investigator");
await page.waitForSelector(".board-row", { timeout: 20000 }); // seeded by seed.py
await page.evaluate(() =>
  [...document.querySelectorAll(".board-row")].find((r) => r.textContent.includes("GigabitEthernet1/0/24")).click(),
);
await page.waitForSelector("aside.detail .timeline", { timeout: 15000 });
await shot("investigator");

await open("analyzer");
await seeText("Plan a change");
await fill(".analyzer", "Action", "device_down");
await settle(300);
await fill(".analyzer", "Device");
await settle(300);
await click("Simulate impact");
await seeText("Impact report");
await shot("analyzer");

await open("chat");
await seeText("Chat AI");
await page.waitForSelector("textarea", { timeout: 15000 });
await page.type("textarea", "Show active alerts"); // one of the demo's own suggestions
await click("Send");
await settle(4000); // the demo answer is typed out
await shot("chat-ai");

await open("pcap");
await page.waitForSelector('.catchup input[type="file"]', { timeout: 15000 });
await (await page.$('.catchup input[type="file"]')).uploadFile(process.env.DEMO_PCAP);
await page.waitForSelector(".cc-workspace:not([hidden])", { timeout: 60000 });
await settle(5000); // the graph arranges itself
await shot("catchup");

// Team dashboards: one from a starter template
await open("dashboard/boards");
await click("New dashboard");
await page.waitForSelector(".board-template", { timeout: 15000 });
await page.evaluate(() =>
  [...document.querySelectorAll(".board-template")]
    .find((b) => !b.textContent.startsWith("Blank dashboard"))
    .click(),
);
await page.waitForSelector("section.board-panel canvas", { timeout: 30000 });
// a template may already be saved; a new dashboard with changes has a Save button
await click("Save").then(() => seeText("Dashboard saved"), () => {});
await shot("dashboards");

// Admin > Data sources: a collector, devices, a provider, and a device's edit form open at its row
await open("admin");
await click("Data sources");
await settle();
await fill('form[aria-label="Add a collector"]', "Collector ID", "moni-snmp-01");
await fill('form[aria-label="Add a collector"]', "Name", "SNMP poller");
await click("Add", 'form[aria-label="Add a collector"]');
await page.waitForSelector(".admin__token code", { timeout: 15000 });
await click("I saved it");
await settle();
for (const [name, ip, vendor, role] of [
  ["DEMO-core-sw-01", "10.20.0.1", "cisco", "switch"],
  ["DEMO-dist-sw-02", "10.20.0.2", "cisco", "switch"],
  ["DEMO-edge-rtr-01", "10.20.0.254", "juniper", "router"],
]) {
  const form = 'form[aria-label="Add a device"]';
  await fill(form, "Name", name);
  await fill(form, "IP address", ip);
  await fill(form, "Vendor", vendor);
  await fill(form, "Role", role);
  await fill(form, "Polled by", "moni-snmp-01");
  await click("Add", form);
  await seeText(ip);
  await settle(300);
}
const provider = 'form[aria-label="Add a provider"]';
await fill(provider, "Name", "Checkmk");
await fill(provider, "Relay addresses", "192.0.2.50");
await click("Add", provider);
await seeText("192.0.2.50");
await page.evaluate(() =>
  document.querySelector('button[aria-label="Edit DEMO-dist-sw-02"]').click(),
);
await page.waitForSelector('form[aria-label="Edit DEMO-dist-sw-02"]', { timeout: 10000 });
await page.evaluate(() => window.scrollTo(0, 0));
await page.evaluate(() =>
  document.querySelector('form[aria-label="Edit DEMO-dist-sw-02"]').scrollIntoView({ block: "center" }),
);
await shot("admin-data-sources");

await click("MCP");
await settle();
await shot("admin-mcp");

// Access and AI, with the OpenAI-compatible (vLLM) server chosen
await click("Access and AI");
await settle();
await fill(".admin", "AI provider", "openai");
await fill(".admin", "Server address", "http://vllm.lab.internal:8000/v1");
await fill(".admin", "Model", "Qwen/Qwen2.5-7B-Instruct");
await page.evaluate(() => window.scrollTo(0, 0));
await shot("admin-access");

// Dark theme
await theme("dark");
await open("dashboard");
await page.reload({ waitUntil: "domcontentloaded" });
await seeText("Total devices");
await shot("dashboard-dark");

await browser.close();
console.log(`Screenshots in ${OUT}`);
