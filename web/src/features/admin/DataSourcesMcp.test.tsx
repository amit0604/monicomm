import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { AdminTabs } from "./AdminTabs";
import { DataSources } from "./DataSources";
import { McpSettings } from "./McpSettings";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const recent = new Date().toISOString();

const COLLECTORS = {
  collectors: [
    {
      id: "moni-snmp-01",
      name: "SNMP VM",
      kind: "snmp",
      address: "192.168.108.20",
      notes: "",
      enabled: true,
      has_token: true,
      last_seen: recent,
      events: 12,
      health: "ok",
    },
    {
      id: "moni-syslog-01",
      name: "Syslog VM",
      kind: "syslog",
      address: "",
      notes: "",
      enabled: true,
      has_token: true,
      last_seen: null,
      events: 0,
      health: "never",
    },
  ],
  unknown: [{ id: "stranger-01", last_seen: recent, events: 3 }],
  ingest: true,
  filtering: true,
};
const DEVICES = {
  devices: [
    {
      id: "d1",
      name: "core-sw-01",
      ip: "10.0.0.1",
      vendor: "cisco",
      role: "switch",
      poller: "moni-snmp-01",
      credential_profile: "snmp_ro",
      enabled: true,
      last_seen: recent,
      seen: ["snmp_metric"],
      health: "ok",
    },
    {
      id: "d2",
      name: "fw-01",
      ip: "10.0.0.9",
      vendor: "fortinet",
      role: "firewall",
      poller: "",
      credential_profile: "",
      enabled: true,
      last_seen: null,
      seen: [],
      health: "never",
    },
  ],
  vendors: ["cisco", "juniper", "other", "fortinet"],
  roles: ["switch", "router", "firewall", "server", "access_point", "other"],
};
const MCP = {
  servers: [
    {
      id: "netbox",
      name: "NetBox",
      url: "http://netbox.corp.internal/mcp",
      enabled: true,
      has_token: true,
      refreshed_at: recent,
      tools: [
        { name: "find_device", description: "Find a device", read_only: true, enabled: false },
        { name: "delete_device", description: "Delete a device", read_only: false, enabled: false },
      ],
    },
  ],
  secret_key: true,
  endpoint: "http://monicomm.corp.internal/api/v1/mcp",
};

const calls: { url: string; method: string; body: unknown }[] = [];
const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
  const method = init?.method ?? "GET";
  calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
  if (url.endsWith("/collectors") && method === "POST")
    return json({ collector: COLLECTORS.collectors[0], token: "secret-token-123" }, 201);
  if (url.endsWith("/collectors")) return json(COLLECTORS);
  if (url.endsWith("/devices") && method === "POST") return json(DEVICES.devices[0], 201);
  if (url.includes("/devices/d") && method === "PUT") return json(DEVICES.devices[1]);
  if (url.endsWith("/devices/import"))
    return json({
      added: 1,
      skipped: [{ line: 2, ip: "10.0.0.1" }],
      errors: [{ line: 4, error: "invalid_ip" }],
    });
  if (url.endsWith("/devices")) return json(DEVICES);
  if (url.endsWith("/providers")) return json({ providers: [], ingest: true });
  if (url.endsWith("/mcp/servers")) return json(MCP);
  if (url.endsWith("/mcp/test")) return json({ ok: true, tools: 2, read_only: 1 });
  if (url.includes("/tools/")) return json(MCP.servers[0]);
  if (url.endsWith("/mcp/tokens") && method === "POST")
    return json({ id: "t1", name: "NOC bot", created_at: recent, token: "mcm_abc" }, 201);
  if (url.endsWith("/mcp/tokens")) return json([]);
  return json({}, 404);
});

beforeEach(() => {
  localStorage.setItem("lang", "en");
  calls.length = 0;
  fetchMock.mockClear();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const show = (ui: React.ReactNode) => render(<I18nProvider>{ui}</I18nProvider>);
const last = (method: string) => [...calls].reverse().find((c) => c.method === method);

describe("Data sources", () => {
  it("lists collectors with whether data arrives, and only listed collectors count", async () => {
    show(<DataSources />);
    const table = (await screen.findAllByRole("table"))[0];
    expect(within(table).getByText("SNMP VM")).toBeInTheDocument();
    expect(within(table).getByText("Receiving")).toBeInTheDocument();
    expect(within(table).getByText("No data yet")).toBeInTheDocument();
    expect(screen.getByText("Only listed collectors")).toBeInTheDocument();
  });

  it("shows a new collector's token once, and offers to list unknown senders", async () => {
    show(<DataSources />);
    fireEvent.click(await screen.findByRole("button", { name: "Add to the list" }));
    const form = screen.getByRole("form", { name: "Add a collector" });
    expect(within(form).getByLabelText("Collector ID")).toHaveValue("stranger-01");
    fireEvent.click(within(form).getByRole("button", { name: "Add" }));
    expect(await screen.findByText("secret-token-123")).toBeInTheDocument();
    expect(screen.getByText(/shown only once/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "I saved it" }));
    expect(screen.queryByText("secret-token-123")).toBeNull();
  });

  it("assigns devices to SNMP collectors only, with a credential profile name", async () => {
    show(<DataSources />);
    expect(await screen.findByText("snmp_ro")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Add a device" });
    const poller = within(form).getByLabelText("Polled by");
    expect(
      within(poller)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Not polled", "SNMP VM"]);
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "dist-sw-01" } });
    fireEvent.change(within(form).getByLabelText("IP address"), { target: { value: "10.0.0.2" } });
    fireEvent.change(poller, { target: { value: "moni-snmp-01" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add" }));
    await screen.findByText("Saved.");
    expect(last("POST")?.body).toMatchObject({
      name: "dist-sw-01",
      ip: "10.0.0.2",
      poller: "moni-snmp-01",
    });
  });
});

describe("Devices to poll", () => {
  it("scrolls the list in its own box and shows typed vendors as typed", async () => {
    show(<DataSources />);
    const box = await screen.findByRole("region", { name: "2 devices" });
    expect(box).toHaveClass("admin__scroll");
    expect(within(box).getByText("Cisco · Switch")).toBeInTheDocument();
    expect(within(box).getByText("fortinet · Firewall")).toBeInTheDocument();
  });

  it("offers typed vendors in the list, and Other lets you type a new one", async () => {
    show(<DataSources />);
    const form = await screen.findByRole("form", { name: "Add a device" });
    const vendor = within(form).getByLabelText("Vendor");
    expect(
      within(vendor)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Cisco", "Juniper", "Other (type a name)", "fortinet"]);
    expect(within(form).queryByLabelText("New vendor (optional)")).toBeNull();
    fireEvent.change(vendor, { target: { value: "other" } });
    fireEvent.change(within(form).getByLabelText("New vendor (optional)"), {
      target: { value: "Palo-Alto " },
    });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "pa-01" } });
    fireEvent.change(within(form).getByLabelText("IP address"), { target: { value: "10.0.0.3" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add" }));
    await screen.findByText("Saved.");
    expect(last("POST")?.body).toMatchObject({ vendor: "palo-alto", role: "switch" });
  });

  it("edits a device with a typed vendor without losing it", async () => {
    show(<DataSources />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit fw-01" }));
    const form = screen.getByRole("form", { name: "Edit fw-01" });
    expect(within(form).getByLabelText("Vendor")).toHaveValue("fortinet");
    expect(within(form).getByLabelText("Role")).toHaveValue("firewall");
  });

  it("opens a device's edit form right under its row, and Esc gives focus back", async () => {
    show(<DataSources />);
    const pencil = await screen.findByRole("button", { name: "Edit fw-01" });
    pencil.focus();
    fireEvent.click(pencil);
    expect(pencil).toHaveAttribute("aria-expanded", "true");
    const form = screen.getByRole("form", { name: "Edit fw-01" });
    // in the next table row after the device, not at the bottom of the page
    expect(form.closest("tr")?.previousElementSibling).toHaveTextContent("fw-01");
    expect(within(form).getByLabelText("Name")).toHaveFocus();
    // the add form at the bottom is still there, empty
    expect(
      within(screen.getByRole("form", { name: "Add a device" })).getByLabelText("Name"),
    ).toHaveValue("");
    fireEvent.keyDown(within(form).getByLabelText("IP address"), { key: "Escape" });
    expect(screen.queryByRole("form", { name: "Edit fw-01" })).toBeNull();
    expect(pencil).toHaveFocus();

    fireEvent.click(pencil);
    const again = screen.getByRole("form", { name: "Edit fw-01" });
    fireEvent.change(within(again).getByLabelText("IP address"), {
      target: { value: "10.0.0.10" },
    });
    fireEvent.click(within(again).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Edit fw-01" })).toBeNull());
    expect(last("PUT")).toMatchObject({
      url: "/api/v1/admin/devices/d2",
      body: { name: "fw-01", ip: "10.0.0.10", vendor: "fortinet" },
    });
  });

  it("imports pasted CSV and lists what was skipped and which lines failed", async () => {
    show(<DataSources />);
    fireEvent.click(await screen.findByRole("button", { name: "Import from CSV" }));
    const form = screen.getByRole("form", { name: "Import devices from CSV" });
    const go = within(form).getByRole("button", { name: "Import" });
    expect(go).toBeDisabled();
    const text = ["name,ip", "core-sw-01,10.0.0.1", "new-1,10.0.0.5", "bad,10.0.0.999"].join("\n");
    fireEvent.change(within(form).getByLabelText("CSV text (paste, or choose a file)"), {
      target: { value: text },
    });
    fireEvent.change(within(form).getByLabelText(/^Polled by/), {
      target: { value: "moni-snmp-01" },
    });
    fireEvent.click(go);
    expect(
      await within(form).findByText("Added 1. Skipped 1 already listed. 1 rows with errors."),
    ).toBeInTheDocument();
    expect(within(form).getByText("Already listed: 10.0.0.1")).toBeInTheDocument();
    expect(within(form).getByText("Line 4: not a valid IP address")).toBeInTheDocument();
    expect(last("POST")).toMatchObject({
      url: "/api/v1/admin/devices/import",
      body: { csv: text, poller: "moni-snmp-01" },
    });
  });
});

describe("MCP", () => {
  it("lets only read-only tools be turned on", async () => {
    show(<McpSettings />);
    const tools = await screen.findByRole("list", { name: "Tools of NetBox" });
    const [readOnly, writes] = within(tools).getAllByRole("checkbox");
    expect(writes).toBeDisabled();
    expect(within(tools).getByText("Can change things: can't be turned on")).toBeInTheDocument();
    fireEvent.click(readOnly);
    await screen.findByText("Saved.");
    expect(last("PUT")).toMatchObject({
      url: "/api/v1/admin/mcp/servers/netbox/tools/find_device",
      body: { enabled: true },
    });
  });

  it("tests a server before adding it", async () => {
    show(<McpSettings />);
    const form = await screen.findByRole("form", { name: "Add an MCP server" });
    fireEvent.change(within(form).getByLabelText("Server URL (Streamable HTTP)"), {
      target: { value: "http://mcp.lab.internal/mcp" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText("Connected: 2 tools, 1 of them read-only.")).toBeInTheDocument();
  });

  it("makes access tokens for Monicomm's own MCP server, shown once", async () => {
    show(<McpSettings />);
    expect(await screen.findByText(MCP.endpoint)).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Make a token" });
    fireEvent.change(within(form).getByLabelText("Who is it for"), {
      target: { value: "NOC bot" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Make a token" }));
    expect(await screen.findByText("mcm_abc")).toBeInTheDocument();
  });
});

describe("Admin tabs", () => {
  it("switches between access, data sources and MCP", async () => {
    show(<AdminTabs />);
    expect(screen.getByRole("tab", { name: "Access and AI" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Data sources" }));
    expect((await screen.findAllByText("SNMP VM")).length).toBeGreaterThan(0);
    fireEvent.keyDown(screen.getByRole("tablist"), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "MCP" })).toHaveAttribute("aria-selected", "true");
  });
});
