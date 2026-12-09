import { fireEvent, render, screen, within } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { DashboardPage } from "./DashboardPage";

const device = {
  id: "d1",
  name: "DEMO-sw-1",
  ip: "192.0.2.1",
  vendor: "Cisco",
  model: null,
  type: "switch",
  status: "critical",
  os_version: null,
  serial: null,
  site: null,
  last_poll_at: null,
  reachable: false,
  ping_ms: null,
  ping_loss_pct: 100,
  last_ping_at: new Date().toISOString(),
  down_since: new Date(Date.now() - 5 * 60_000).toISOString(),
};
const slowFirewall = {
  ...device,
  id: "d2",
  name: "DEMO-fw-1",
  type: "firewall",
  status: "warning",
  reachable: true,
  ping_ms: 250,
  ping_loss_pct: 0,
  down_since: null,
};
const notPinged = { ...slowFirewall, id: "d3", name: "DEMO-x-1", reachable: null, ping_ms: null };
const checkmkHost = {
  ...slowFirewall,
  id: "d4",
  name: "acc-sw-07",
  status: "online",
  sources: ["checkmk"],
  provider_state: "up",
};
const problems = [
  {
    source: "checkmk",
    object: "Interface Gi1/0/2",
    state: "critical",
    since: new Date(Date.now() - 10 * 60_000).toISOString(),
    output: "CRIT - (down)",
  },
];
const event = {
  id: "e1",
  kind: "syslog",
  severity: "crit",
  severity_group: "critical",
  device_id: "d1",
  device_name: "DEMO-sw-1",
  source_ip: "192.0.2.1",
  received_at: new Date().toISOString(),
  message: "link down",
};
const noMetrics = { cpu_pct: null, memory_pct: 50, temperature_c: null, uptime_seconds: null };
const by_status = { online: 0, warning: 0, critical: 1, suspected_offline: 0, offline: 0 };

function reply(url: string): unknown {
  if (url.includes("/summary"))
    return {
      source: "demo",
      devices: { total: 1, by_status },
      open_alerts: [],
      recent_events: [event],
    };
  if (url.includes("/devices/d4"))
    return {
      source: "live",
      ping_warn_ms: 200,
      device: { ...checkmkHost, interfaces: [], metrics: noMetrics, provider_problems: problems },
      events: [],
    };
  if (url.includes("/devices/d1"))
    return {
      source: "demo",
      ping_warn_ms: 200,
      device: { ...device, interfaces: [], metrics: noMetrics },
      events: [event],
    };
  if (url.includes("/devices")) {
    const items = url.includes("q=zzz") ? [] : [device, slowFirewall, notPinged, checkmkHost];
    return { source: "demo", total: 3, ping_warn_ms: 200, vendors: ["Cisco"], items };
  }
  return { source: "demo", total: 1, items: [event] };
}

const ok = (url: string) => Promise.resolve(new Response(JSON.stringify(reply(url))));
const fetchMock = vi.fn(ok);

beforeEach(() => {
  localStorage.setItem("lang", "en");
  fetchMock.mockReset().mockImplementation(ok);
  vi.stubGlobal("fetch", fetchMock);
  render(
    <I18nProvider>
      <DashboardPage />
    </I18nProvider>,
  );
});
afterEach(() => vi.unstubAllGlobals());

const tab = (name: string) =>
  within(screen.getByRole("navigation", { name: "Dashboard sections" })).getByRole("button", {
    name,
  });

describe("DashboardPage", () => {
  it("opens the device an alert link points to (#/dashboard/device/<id>)", async () => {
    window.location.hash = "/dashboard/device/d1";
    expect(await screen.findByText("Device information")).toBeInTheDocument();
    // Back to the list drops the device from the address, so the same link works again.
    fireEvent.click(tab("Devices"));
    expect(window.location.hash).toBe("#/dashboard");
    expect(await screen.findByRole("button", { name: "DEMO-sw-1" })).toBeInTheDocument();
  });

  it("labels demo data and shows the counts", async () => {
    expect(await screen.findByText("DEMO")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Total devices/ })).toHaveTextContent("1");
  });

  it("opens device details from the table and shows missing values as missing", async () => {
    fireEvent.click(tab("Devices"));
    fireEvent.click(await screen.findByRole("button", { name: "DEMO-sw-1" }));
    expect(await screen.findByText("Device information")).toBeInTheDocument();
    expect(screen.getAllByText("No data")).toHaveLength(3);
    expect(screen.getByText("Unassigned")).toBeInTheDocument();
  });

  it("shows ping like the Pinger: round trip, slow as a warning, no answer and since when", async () => {
    fireEvent.click(tab("Devices"));
    const row = (name: string) =>
      screen.getByRole("button", { name }).closest("tr") as HTMLTableRowElement;
    await screen.findByRole("button", { name: "DEMO-sw-1" });
    expect(row("DEMO-sw-1")).toHaveTextContent(/No answer\s*since 5 minutes ago/);
    expect(within(row("DEMO-fw-1")).getByText("250 ms")).toBeInTheDocument();
    expect(row("DEMO-fw-1").querySelector("[data-status='warning']")).not.toBeNull();
    expect(row("DEMO-x-1")).toHaveTextContent("Not pinged");
  });

  it("shows packet loss, last ping and down since on the device page", async () => {
    fireEvent.click(tab("Devices"));
    fireEvent.click(await screen.findByRole("button", { name: "DEMO-sw-1" }));
    expect(await screen.findByText("Packet loss")).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("Down since")).toBeInTheDocument();
  });

  it("tags Checkmk devices and lists Checkmk's problems on the device page", async () => {
    fireEvent.click(tab("Devices"));
    const name = await screen.findByRole("button", { name: "acc-sw-07" });
    expect(name.closest("td")).toHaveTextContent("Checkmk");
    expect(
      (screen.getByRole("button", { name: "DEMO-sw-1" }).closest("td") as HTMLElement).textContent,
    ).not.toContain("Checkmk");
    fireEvent.click(name);
    expect(await screen.findByText("Host state")).toBeInTheDocument();
    expect(screen.getByText("Up")).toBeInTheDocument();
    const problem = screen.getByText("Interface Gi1/0/2").closest("li") as HTMLElement;
    expect(problem).toHaveTextContent(/Critical.*CRIT - \(down\).*10 minutes ago/);
  });

  it("opens the device list filtered from a status row", async () => {
    fireEvent.click(await screen.findByTitle("Critical: 1 (100%)"));
    await screen.findByRole("button", { name: "DEMO-sw-1" });
    expect(fetchMock.mock.lastCall?.[0]).toContain("status=critical");
  });

  it("searches, shows the empty state and clears", async () => {
    fireEvent.click(tab("Devices"));
    await screen.findByRole("button", { name: "DEMO-sw-1" });
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "zzz" } });
    expect(await screen.findByText("No results")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Clear filters" })[0]);
    expect(await screen.findByRole("button", { name: "DEMO-sw-1" })).toBeInTheDocument();
  });

  it("filters events by severity", async () => {
    fireEvent.click(tab("Events"));
    await screen.findByText("link down");
    fireEvent.change(screen.getByLabelText("All severities"), { target: { value: "critical" } });
    await vi.waitFor(() => expect(fetchMock.mock.lastCall?.[0]).toContain("severity=critical"));
  });

  it("shows an error and recovers on retry", async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(new Response("{}", { status: 503 })));
    fireEvent.click(tab("Devices"));
    expect(await screen.findByRole("alert")).toHaveTextContent("No data source");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "DEMO-sw-1" })).toBeInTheDocument();
  });
});
