import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { SessionContext, type User } from "../auth/session";
import { MapperPage } from "./MapperPage";
import { TOPOLOGY } from "./testData";

// jsdom has no canvas: a stand-in graph engine that records what the page draws and lets the
// tests tap nodes the way a user would.
const graph = vi.hoisted(() => ({
  added: [] as { group: string; data: Record<string, unknown> }[],
  handlers: {} as Record<string, (e: { target: unknown }) => void>,
  layouts: [] as string[],
  locked: false,
}));
vi.mock("cytoscape", () => ({
  default: vi.fn(() => {
    const collection = {
      remove: vi.fn(),
      select: vi.fn(),
      unselect: vi.fn(),
      addClass: vi.fn(),
      removeClass: vi.fn(),
      closedNeighborhood: () => collection,
      connectedNodes: () => collection,
      connectedEdges: () => collection,
      union: () => collection,
      filter: (keep: (e: { id(): string; degree(): number }) => boolean): unknown => {
        keep({ id: () => "l1", degree: () => 1 });
        return collection;
      },
      layout: (o: { name: string }) => ({ run: () => graph.layouts.push(o.name) }),
      boundingBox: () => ({ x1: 0, x2: 1, y1: 0, y2: 1 }),
      shift: vi.fn(),
      forEach: vi.fn(),
      length: 1,
    };
    const core = {
      on: vi.fn((event: string, selector: unknown, handler?: (e: { target: unknown }) => void) => {
        if (typeof selector === "string" && handler)
          graph.handlers[`${event} ${selector}`] = handler;
      }),
      style: vi.fn(),
      elements: () => collection,
      nodes: () => collection,
      edges: () => collection,
      getElementById: () => collection,
      add: vi.fn((els: typeof graph.added) => {
        graph.added = els;
        return collection;
      }),
      layout: (o: { name: string }) => ({ run: () => graph.layouts.push(o.name) }),
      fit: vi.fn(),
      resize: vi.fn(),
      destroy: vi.fn(),
      autoungrabify: vi.fn((on: boolean) => {
        graph.locked = on;
      }),
    };
    return core;
  }),
}));

function respond(status: number, body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );
}

function renderPage(role?: User["role"]) {
  const page = (
    <I18nProvider>
      <MapperPage theme="light" />
    </I18nProvider>
  );
  return render(
    role ? (
      <SessionContext.Provider value={{ user: { name: "u", role }, signOut: () => {} }}>
        {page}
      </SessionContext.Provider>
    ) : (
      page
    ),
  );
}

const table = () => screen.getByRole("table");
const rows = () => within(table()).getAllByRole("row").slice(1);

beforeEach(() => {
  localStorage.clear();
  graph.added = [];
  graph.layouts = [];
  graph.handlers = {};
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("Mapper page", () => {
  it("labels demo data and draws every device and link, with the port at each end", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    expect(await screen.findByText("Demo data – not a real network")).toBeInTheDocument();
    expect(screen.getByText("5 devices · 3 links")).toBeInTheDocument();

    await waitFor(() => expect(graph.added).toHaveLength(8));
    const edge = graph.added.find((e) => e.data.id === "l1")!;
    expect(edge.data).toMatchObject({
      source: "sw",
      target: "rtr",
      aPort: "Gi1/0/1",
      bPort: "ge-0/0/0",
    });
    // a link that isn't up carries its status as text on the map, not only as a line style
    expect(graph.added.find((e) => e.data.id === "l2")!.data.mark).toBe("✕ Down");
    expect(graph.added.find((e) => e.data.id === "l2")!.data.line).toBe("dotted");
  });

  it("shows no DEMO label for live data", async () => {
    respond(200, { ...TOPOLOGY, source: "live" });
    renderPage();
    expect(await screen.findByText("5 devices · 3 links")).toBeInTheDocument();
    // Not in the page at all: CSS that sets display would override a `hidden` attribute.
    expect(screen.queryByText("DEMO")).toBeNull();
    expect(screen.queryByText("Demo data – not a real network")).toBeNull();
  });

  it("shows a legend with every device type, link type and status, each with text", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    const legend = await screen.findByRole("region", { name: "Legend" });
    const types = within(legend).getByRole("list", { name: "Device types" });
    for (const name of ["Router", "Switch", "Firewall", "Server", "Virtual machine", "Unknown"])
      expect(within(types).getByText(name)).toBeInTheDocument();
    for (const name of ["Fiber", "Copper", "Wireless", "WAN / VPN"])
      expect(within(legend).getByText(name)).toBeInTheDocument();
    const lines = within(legend).getByRole("list", { name: "The line style shows the status" });
    for (const name of ["Up", "Degraded", "Down", "Unknown"])
      expect(within(lines).getByText(name)).toBeInTheDocument();
  });

  it("draws each device with its type's icon", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await waitFor(() => expect(graph.added.length).toBeGreaterThan(0));
    const icons = graph.added.filter((e) => e.group === "nodes").map((e) => String(e.data.icon));
    expect(icons.every((i) => i.startsWith("data:image/svg+xml"))).toBe(true);
    expect(new Set(icons).size).toBeGreaterThan(1);
  });

  it("lists links with both ends, type, speed, status and reason", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await screen.findByRole("table");
    expect(rows()).toHaveLength(3);
    const down = rows()[1];
    expect(down).toHaveTextContent("sw-1");
    expect(down).toHaveTextContent("Gi1/0/2");
    expect(down).toHaveTextContent("srv-1");
    expect(down).toHaveTextContent("eth0");
    expect(down).toHaveTextContent("Copper");
    expect(down).toHaveTextContent("1 Gb/s");
    expect(down).toHaveTextContent("Down");
    expect(down).toHaveTextContent("A device on this link is offline");
  });

  it("tags links Checkmk reported, and says where they come from", async () => {
    const links = TOPOLOGY.links.map((l, i) =>
      i === 0 ? { ...l, origin: "checkmk_lldp" } : i === 2 ? { ...l, origin: "checkmk_parent" } : l,
    );
    respond(200, { ...TOPOLOGY, links });
    renderPage();
    await screen.findByRole("table");
    expect(rows()[0]).toHaveTextContent("Checkmk");
    expect(rows()[1]).not.toHaveTextContent("Checkmk");
    expect(rows()[2]).toHaveTextContent("Checkmk parent");
    fireEvent.click(within(rows()[0]).getByRole("button"));
    expect(
      await screen.findByText("Reported by Checkmk: LLDP neighbors in its HW/SW inventory."),
    ).toBeInTheDocument();
  });

  it("filters by link type and by status", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Fiber", pressed: true }));
    expect(rows()).toHaveLength(2);
    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), {
      target: { value: "degraded" },
    });
    expect(rows()).toHaveLength(1);
    expect(rows()[0]).toHaveTextContent("Wireless");
    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), { target: { value: "up" } });
    expect(screen.getByText("No links match these filters.")).toBeInTheDocument();
  });

  it("arranges the map as a mesh, or as a hierarchy, and a filter moves nothing", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await waitFor(() => expect(graph.layouts).toEqual(["preset", "cose"]));
    fireEvent.click(screen.getByRole("button", { name: "Hierarchy", pressed: false }));
    await waitFor(() => expect(graph.layouts).toEqual(["preset", "cose", "preset"]));
    fireEvent.click(screen.getByRole("button", { name: "Fiber", pressed: true }));
    await waitFor(() => expect(graph.layouts).toEqual(["preset", "cose", "preset", "preset"]));
  });

  it("remembers the arrangement, and Reset layout arranges the map again", async () => {
    respond(200, TOPOLOGY);
    const first = renderPage();
    await waitFor(() => expect(graph.layouts).toEqual(["preset", "cose"]));
    fireEvent.click(screen.getByRole("button", { name: "Hierarchy", pressed: false }));
    await waitFor(() => expect(graph.layouts).toHaveLength(3));
    first.unmount();

    graph.layouts = [];
    renderPage();
    await screen.findByRole("button", { name: "Hierarchy", pressed: true });
    await waitFor(() => expect(graph.layouts).toEqual(["preset"]));
    fireEvent.click(screen.getByRole("button", { name: "Reset layout" }));
    await waitFor(() => expect(graph.layouts).toEqual(["preset", "preset"]));
    // for everyone: the shared positions of this arrangement are cleared on the server
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/mapper/positions/hierarchy",
      expect.objectContaining({ method: "DELETE" }),
    );
  });

  it("saves a moved device on the server, so everyone sees it there", async () => {
    respond(200, TOPOLOGY);
    renderPage("technician");
    await waitFor(() => expect(graph.handlers["dragfree node"]).toBeDefined());
    expect(graph.locked).toBe(false);
    act(() =>
      graph.handlers["dragfree node"]({
        target: { id: () => "sw", position: () => ({ x: 4, y: 2 }) },
      }),
    );
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        "/api/v1/mapper/positions",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ arrangement: "mesh", positions: { sw: { x: 4, y: 2 } } }),
        }),
      ),
    );
  });

  it("lets viewers look at the shared layout but not move devices or reset it", async () => {
    respond(200, TOPOLOGY);
    renderPage("viewer");
    await waitFor(() => expect(graph.layouts.length).toBeGreaterThan(0));
    expect(graph.locked).toBe(true);
    expect(screen.queryByRole("button", { name: "Reset layout" })).toBeNull();
  });

  it("shows how each link of a device was learned, and from which device", async () => {
    const [l1, ...rest] = TOPOLOGY.links;
    respond(200, {
      ...TOPOLOGY,
      links: [
        { ...l1, protocol: "mac_table", learned_from: "sw-core", arp_from: "rtr-1" },
        ...rest,
      ],
    });
    renderPage();
    const row = await screen.findByRole("button", { name: /Gi1\/0\/1/ }, { timeout: 3000 });
    fireEvent.click(row);
    const details = await screen.findByRole("region", { name: "Details" }).catch(() => null);
    const scope = details ?? document.body;
    expect(within(scope).getAllByText("MAC table").length).toBeGreaterThan(0);
    expect(within(scope).getAllByText("sw-core").length).toBeGreaterThan(0);
    expect(within(scope).getAllByText("rtr-1").length).toBeGreaterThan(0);
  });

  it("flags links not seen for long, and keeps one on request", async () => {
    const [l1, ...rest] = TOPOLOGY.links;
    const old = new Date(Date.now() - 30 * 3_600_000).toISOString();
    const body = {
      ...TOPOLOGY,
      unseen_alert_hours: 24,
      links: [
        { ...l1, key: "k1", seen: false, last_seen_at: old, status: "unknown", reason: "not_seen" },
        ...rest,
      ],
    };
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    renderPage();
    const banner = await screen.findByRole("region", { name: "1 link(s) not seen for over 24 h" });
    expect(within(banner).getByText(/not seen since/)).toBeInTheDocument();
    fireEvent.click(within(banner).getByRole("button", { name: "Keep" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/mapper/links/acknowledge",
        expect.objectContaining({ method: "POST", body: JSON.stringify({ key: "k1" }) }),
      ),
    );
  });

  it("opens link details from the table, and device details from the link's end", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await screen.findByRole("table");
    fireEvent.click(within(rows()[2]).getByRole("button"));
    const details = () =>
      screen.getByRole("heading", { level: 2, name: "Details" }).closest("section")!;
    expect(details()).toHaveTextContent("Reported by the link's controller");
    expect(details()).toHaveTextContent("867 Mb/s");

    fireEvent.click(within(details()).getAllByRole("button", { name: /ap-1/ })[0]);
    const device = screen.getByRole("heading", { level: 2, name: "ap-1" }).closest("section")!;
    expect(device).toHaveTextContent("Access point");
    expect(device).toHaveTextContent("Radio1");
    expect(device).toHaveTextContent("rtr-1");
  });

  it("taps on the map select a device, and a device with no links says so", async () => {
    respond(200, TOPOLOGY);
    renderPage();
    await screen.findByRole("table");
    // the table can render before the map has registered its handlers when the suite runs under load
    await waitFor(() => expect(graph.handlers["tap node"]).toBeTypeOf("function"));
    act(() => graph.handlers["tap node"]({ target: { id: () => "lonely" } }));
    const device = screen.getByRole("heading", { level: 2, name: "lonely-1" }).closest("section")!;
    expect(device).toHaveTextContent("No known links");
    fireEvent.click(within(device).getByRole("button", { name: "Close details" }));
    expect(screen.getByText(/Select a device or a link/)).toBeInTheDocument();
  });

  it("says when no data source is connected, and retries", async () => {
    respond(503, { detail: "no_data_source" });
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("No data source is connected");
    respond(200, TOPOLOGY);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("treats a reply that isn't a topology as a failure", async () => {
    respond(200, []);
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the network map");
  });

  it("warns about links to devices that are not in the inventory", async () => {
    respond(200, { ...TOPOLOGY, unresolved_links: 2 });
    renderPage();
    expect(
      await screen.findByText(/2 links point to devices that are not in the inventory/),
    ).toBeInTheDocument();
  });

  it("says why each device has no link and what to do, and lists links left off the map", async () => {
    const node = TOPOLOGY.nodes[0];
    respond(200, {
      ...TOPOLOGY,
      unresolved_links: 1,
      unlinked: [
        {
          device_id: node.id,
          name: node.name,
          ip: node.ip,
          reason: "busy_port",
          switch: "sw-9",
          port: "Gi1/0/7",
          macs: 12,
        },
      ],
      unresolved: [
        {
          learned_from: "sw-9",
          a: { device: "sw-9", port: "Gi1/0/1" },
          b: { device: "phone-12", port: "?" },
          protocol: "cdp",
        },
      ],
    });
    renderPage();
    const summary = await screen.findByText("1 devices not connected · 1 links left off the map");
    fireEvent.click(summary);
    expect(screen.getByText(/Its MAC is on sw-9 Gi1\/0\/7, with 12 MACs/)).toBeInTheDocument();
    expect(screen.getByText(/Turn on LLDP on the device/)).toBeInTheDocument();
    expect(screen.getByText("phone-12 ?")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: node.name })[0]);
    expect(screen.queryByText(/Select a device or a link/)).not.toBeInTheDocument();
  });
});
