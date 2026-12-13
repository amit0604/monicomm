import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../../i18n";
import type { Board, BoardSummary, Panel, Spec } from "./api";
import Boards from "./Boards";
import { adaptQuery, retype } from "./Editor";
import { getTimeRange, setTimeRange } from "../../../lib/timeRange";

// jsdom has no canvas: the chart is replaced by its accessible label.
vi.mock("./Chart", () => ({
  Chart: (p: { label: string; kind: string }) => (
    <div role="img" aria-label={p.label} data-kind={p.kind} />
  ),
}));

const ID = "0ad85b3b-7f5f-47f6-aff0-d88d50724cef";
const summary: BoardSummary = {
  id: ID,
  title: "Core network",
  description: "For the NOC",
  owner: "local",
  sharing: "everyone",
  version: 4,
  updated_at: new Date().toISOString(),
  updated_by: "local",
  starred: false,
  can_edit: true,
  can_share: true,
  shared: false,
};
const panel = (p: Partial<Panel>): Panel => ({
  id: "p",
  type: "timeseries",
  title: "",
  x: 0,
  y: 0,
  w: 6,
  h: 4,
  queries: [],
  options: {},
  ...p,
});
const board: Board = {
  ...summary,
  shares: [],
  spec: {
    schema_version: 1,
    time: "24h",
    refresh_s: 0,
    panels: [
      panel({ id: "a", title: "CPU", queries: [{ metric: "cpu_pct", group_by: "device" }] }),
      panel({
        id: "b",
        type: "stat",
        title: "Ping",
        queries: [{ metric: "ping_rtt_ms", group_by: "none" }],
        options: { warn: 10, crit: 50 },
      }),
      panel({
        id: "c",
        type: "table",
        title: "Errors",
        queries: [{ metric: "if_in_errors_ps", group_by: "device", shape: "total" }],
      }),
      panel({ id: "d", type: "status", title: "Devices" }),
      panel({ id: "e", type: "text", title: "Note", options: { text: "<b>call 4400</b>" } }),
    ],
  },
};
const device = {
  id: "demo-1",
  name: "core-1",
  ip: "192.0.2.1",
  vendor: "Cisco",
  model: null,
  type: "router",
  status: "online",
  os_version: null,
  serial: null,
  site: "HQ",
  last_poll_at: null,
  reachable: true,
  ping_ms: 2,
  ping_loss_pct: 0,
  last_ping_at: null,
  down_since: null,
};
const catalog = {
  metrics: [
    {
      id: "cpu_pct",
      label: "CPU",
      unit: "percent",
      instance: "component",
      default_agg: "max",
      aggs: ["avg", "max"],
      group_bys: ["none", "device", "instance"],
      events: false,
    },
    {
      id: "ping_rtt_ms",
      label: "Ping round trip",
      unit: "ms",
      instance: "none",
      default_agg: "avg",
      aggs: ["avg"],
      group_bys: ["none", "device"],
      events: false,
    },
  ],
  max_queries: 10,
  max_series: 8,
  raw_days: 30,
  hourly_days: 365,
};

function queryReply(body: { queries: { metric: string; shape?: string }[] }) {
  return {
    source: "demo",
    from: "",
    to: "",
    results: body.queries.map((q) => ({
      metric: q.metric,
      unit: q.metric === "ping_rtt_ms" ? "ms" : "percent",
      agg: "max",
      group_by: "device",
      interval_s: 60,
      resolution: "raw",
      series:
        q.shape === "total"
          ? []
          : [
              {
                name: "core-1",
                group: "192.0.2.1",
                points: [{ t: "2026-12-01T00:00:00Z", v: 6.5 }],
              },
            ],
      totals: q.shape === "total" ? [{ name: "core-1", group: "192.0.2.1", value: 0.25 }] : [],
    })),
  };
}

let saved: unknown[] = [];
let created: unknown[] = [];
let queried: { filters?: { device_ids?: string[] } }[][] = [];
let shared: unknown[] = [];
let archived: string[] = [];
let saveStatus = 200;

function respond(url: string, init?: RequestInit): Response {
  const method = init?.method ?? "GET";
  const json = (body: unknown, status = 200) =>
    new Response(status === 204 ? null : JSON.stringify(body), { status });
  if (url.endsWith("/api/v1/auth/me")) return json({ detail: "login_off" }, 404);
  if (url.endsWith("/api/v1/dashboard/devices"))
    return json({ source: "demo", total: 1, ping_warn_ms: 200, vendors: [], items: [device] });
  if (url.endsWith("/api/v1/dashboard/events"))
    return json({ source: "demo", total: 0, items: [] });
  if (url.endsWith("/catalog")) return json(catalog);
  if (url.endsWith("/query")) {
    const body = JSON.parse(String(init?.body));
    queried.push(body.queries);
    return json(queryReply(body));
  }
  if (url.endsWith("/star")) return json(null, 204);
  if (url.endsWith("/archive")) {
    archived.push(method);
    return json(null, 204);
  }
  if (url.endsWith("/dashboards/teams"))
    return json([{ id: "7e3c2a1b-0000-4000-8000-000000000001", name: "Night shift" }]);
  if (url.endsWith("/shares")) {
    const body = JSON.parse(String(init?.body)) as { sharing: string; shares: unknown[] };
    shared.push(body);
    return json({ ...board, sharing: body.sharing, shared: body.shares.length > 0 });
  }
  if (url.endsWith("/api/v1/dashboards") && method === "GET")
    return json({ can_create: true, items: [{ ...summary, archived: archived.at(-1) === "PUT" }] });
  if (url.endsWith("/api/v1/dashboards") && method === "POST") {
    created.push(JSON.parse(String(init?.body)));
    return json(
      { ...board, id: "11111111-1111-1111-1111-111111111111", title: "New dashboard" },
      201,
    );
  }
  if (url.endsWith(ID) && method === "PUT") {
    saved.push(JSON.parse(String(init?.body)));
    return saveStatus === 200
      ? json({ ...board, version: 5 })
      : json({ detail: { code: "version_conflict", version: 5, updated_by: "tom" } }, 409);
  }
  if (url.includes("/api/v1/dashboards/")) return json(board);
  return json({ detail: "not_found" }, 404);
}

// jsdom has no showModal: open the dialog the plain way so it is visible to queries.
HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
  this.open = true;
};

beforeEach(() => {
  saved = [];
  created = [];
  archived = [];
  queried = [];
  shared = [];
  sessionStorage.clear();
  saveStatus = 200;
  window.location.hash = "#/dashboard/boards";
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => Promise.resolve(respond(url, init))),
  );
});
afterEach(() => vi.unstubAllGlobals());

const renderBoards = (onDevice = vi.fn()) =>
  render(
    <I18nProvider>
      <Boards onDevice={onDevice} />
    </I18nProvider>,
  );

describe("dashboards list", () => {
  it("lists dashboards, filters by search and starred, and stars one", async () => {
    renderBoards();
    expect(await screen.findByRole("button", { name: "Core network" })).toBeInTheDocument();
    expect(screen.getByText("Everyone")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search dashboards" }), {
      target: { value: "nothing like it" },
    });
    expect(screen.getByText("No dashboards match")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });

    fireEvent.click(screen.getByRole("button", { name: "Starred" }));
    expect(screen.getByText("No dashboards match")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(screen.getByRole("button", { name: "Star: Core network" }));
    await screen.findByRole("button", { name: "Remove the star: Core network" });
  });

  it("creates a dashboard from a starter template and opens it", async () => {
    renderBoards();
    fireEvent.click(await screen.findByRole("button", { name: "New dashboard" }));
    const picker = await screen.findByRole("dialog", { name: "New dashboard" });
    fireEvent.click(within(picker).getByRole("button", { name: /Device health/ }));
    await waitFor(() => expect(created).toHaveLength(1));
    const body = created[0] as { title: string; sharing: string; spec: Spec };
    expect(body).toMatchObject({ title: "Device health", sharing: "private" });
    expect(body.spec.variables).toEqual([{ name: "device", value: "" }]);
    expect(body.spec.panels.every((p) => p.x + p.w <= 12)).toBe(true);
    expect(body.spec.panels[0].queries[0].filters?.device_ids).toEqual(["$device"]);
    await waitFor(() =>
      expect(window.location.hash).toBe("#/dashboard/boards/11111111-1111-1111-1111-111111111111"),
    );
  });
});

describe("a dashboard", () => {
  it("shows every panel, and a series opens its device", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    const onDevice = vi.fn();
    renderBoards(onDevice);
    expect(
      await screen.findByRole("heading", { name: "Core network", level: 2 }),
    ).toBeInTheDocument();

    const cpu = await screen.findByRole("region", { name: "CPU" });
    expect(await within(cpu).findByRole("img", { name: "CPU" })).toHaveAttribute(
      "data-kind",
      "timeseries",
    );

    const ping = screen.getByRole("region", { name: "Ping" });
    expect(await within(ping).findByText("6.5 ms")).toBeInTheDocument();
    expect(within(ping).getByText("OK")).toBeInTheDocument(); // status is text + icon, not color alone

    const errors = screen.getByRole("region", { name: "Errors" });
    fireEvent.click(await within(errors).findByRole("button", { name: "core-1" }));
    expect(onDevice).toHaveBeenCalledWith("demo-1");

    const devices = screen.getByRole("region", { name: "Devices" });
    expect(await within(devices).findByText("Online")).toBeInTheDocument();

    // a text panel is plain text: markup is shown, never rendered
    expect(screen.getByText("<b>call 4400</b>")).toBeInTheDocument();
  });

  it("edits, saves with the version it started from, and handles a conflict", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    renderBoards();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Title" }), {
      target: { value: "Core network v2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ title: "Core network v2", version: 4 });
    expect(saved[0]).not.toHaveProperty("sharing"); // who sees it changes only in the share dialog

    saveStatus = 409;
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("saved this dashboard while you were editing");
    expect(within(alert).getByRole("button", { name: "Save mine as a copy" })).toBeInTheDocument();
  });

  it("shares with a group and a team, with view or edit rights", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    renderBoards();
    fireEvent.click(await screen.findByRole("button", { name: "Share" }));
    const dialog = await screen.findByRole("dialog", { name: "Share “Core network”" });
    expect(within(dialog).getByText("Not shared with anyone yet.")).toBeInTheDocument();

    fireEvent.change(within(dialog).getByRole("textbox", { name: /AD or SSO group/ }), {
      target: { value: "NOC" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    fireEvent.change(within(dialog).getByRole("combobox", { name: "Rights for Group: NOC" }), {
      target: { value: "edit" },
    });

    fireEvent.change(within(dialog).getByRole("combobox", { name: "Share with" }), {
      target: { value: "team" },
    });
    const team = within(dialog).getByRole("combobox", { name: "Team" });
    await within(team).findByRole("option", { name: "Night shift" });
    fireEvent.change(team, { target: { value: "7e3c2a1b-0000-4000-8000-000000000001" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    expect(within(dialog).getByText("Night shift")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("radio", { name: /Only the people/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(shared).toHaveLength(1));
    expect(shared[0]).toEqual({
      sharing: "private",
      shares: [
        { kind: "group", value: "NOC", can_edit: true },
        { kind: "team", value: "7e3c2a1b-0000-4000-8000-000000000001", can_edit: false },
      ],
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByText(/Shared/)).toBeInTheDocument();
  });

  it("hides share and delete from someone who can only edit", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        Promise.resolve(
          url.endsWith(ID) && (init?.method ?? "GET") === "GET"
            ? new Response(JSON.stringify({ ...board, can_share: false }), { status: 200 })
            : respond(url, init),
        ),
      ),
    );
    renderBoards();
    expect(await screen.findByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Share" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Archive (hide from my list)" })).toBeVisible();
    expect(screen.queryByRole("menuitem", { name: "Delete dashboard" })).not.toBeInTheDocument();
  });

  it("deletes from the More menu after a confirm", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetchMock = vi.fn((url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === "DELETE" ? new Response(null, { status: 204 }) : respond(url, init),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderBoards();
    fireEvent.click(await screen.findByRole("button", { name: "More actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete dashboard" }));
    expect(confirm).toHaveBeenCalled();
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/dashboards/${ID}`),
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
    expect(await screen.findByRole("heading", { name: "Dashboards" })).toBeInTheDocument();
    confirm.mockRestore();
  });

  it("archives from the More menu, and the Archived view brings it back", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    renderBoards();
    fireEvent.click(await screen.findByRole("button", { name: "More actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Archive (hide from my list)" }));
    await waitFor(() => expect(archived).toEqual(["PUT"]));

    // back in the list, where All hides it
    const archivedTab = await screen.findByRole("button", { name: "Archived" });
    expect(await screen.findByText("No dashboards match")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Core network" })).not.toBeInTheDocument();
    fireEvent.click(archivedTab);
    expect(await screen.findByRole("button", { name: "Core network" })).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Unarchive (back to my list): Core network" }),
    );
    await waitFor(() => expect(archived).toEqual(["PUT", "DELETE"]));
    expect(await screen.findByText("No archived dashboards")).toBeInTheDocument();
  });

  it("deletes an archived dashboard from the Archived view, after asking", async () => {
    archived = ["PUT"];
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    render(
      <I18nProvider>
        <Boards onDevice={() => {}} />
      </I18nProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Archived" }));
    const remove = await screen.findByRole("button", { name: "Delete dashboard: Core network" });
    fireEvent.click(remove);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("deleted for everyone"));
    expect(screen.getByText("Core network")).toBeInTheDocument();

    fireEvent.click(remove);
    expect(await screen.findByText("No archived dashboards")).toBeInTheDocument();
    confirm.mockRestore();
  });

  it("fills a variable from its drop-down into the panel queries", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    const withVar: Board = {
      ...board,
      spec: {
        ...board.spec,
        variables: [{ name: "device", value: "" }],
        panels: [
          panel({
            id: "a",
            title: "CPU",
            queries: [
              { metric: "cpu_pct", group_by: "device", filters: { device_ids: ["$device"] } },
            ],
          }),
        ],
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        Promise.resolve(
          url.endsWith(ID) && (init?.method ?? "GET") === "GET"
            ? new Response(JSON.stringify(withVar), { status: 200 })
            : respond(url, init),
        ),
      ),
    );
    renderBoards();
    const choose = await screen.findByRole("combobox", { name: "Device" });
    await waitFor(() => expect(queried.at(-1)?.[0].filters?.device_ids).toEqual([])); // all
    await within(choose).findByRole("option", { name: "core-1" });
    fireEvent.change(choose, { target: { value: "demo-1" } });
    await waitFor(() => expect(queried.at(-1)?.[0].filters?.device_ids).toEqual(["demo-1"]));
  });

  it("follows the top bar's time range, and kiosk mode is dark until left", async () => {
    window.location.hash = `#/dashboard/boards/${ID}`;
    document.documentElement.dataset.theme = "light";
    renderBoards();
    const range = await screen.findByRole("combobox", { name: "Time range" });
    expect(range).toHaveValue("24h"); // the dashboard's saved range
    act(() => setTimeRange("7d")); // what the top bar does
    expect(range).toHaveValue("7d");
    fireEvent.change(range, { target: { value: "1h" } });
    expect(getTimeRange()).toBe("1h");

    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Kiosk mode (wall screen)" }));
    expect(await screen.findByRole("region", { name: "Core network" })).toHaveClass("board-kiosk");
    expect(window.location.hash).toBe(`#/dashboard/boards/${ID}?kiosk=1`);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Leave kiosk mode" }));
    expect(await screen.findByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.location.hash).toBe(`#/dashboard/boards/${ID}`);
  });

  it("shows a missing dashboard as not found", async () => {
    window.location.hash = "#/dashboard/boards/22222222-2222-2222-2222-222222222222";
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        Promise.resolve(
          url.includes("22222222")
            ? new Response(JSON.stringify({ detail: "not_found" }), { status: 404 })
            : respond(url, init),
        ),
      ),
    );
    renderBoards();
    expect(await screen.findByText("Dashboard not found")).toBeInTheDocument();
  });
});

describe("panel editor rules", () => {
  it("fits the query to the panel type", () => {
    const cpu = catalog.metrics[0] as never;
    expect(adaptQuery("stat", { metric: "cpu_pct", group_by: "device" }, cpu)).toMatchObject({
      group_by: "none",
      shape: "series",
    });
    expect(adaptQuery("bar", { metric: "cpu_pct", group_by: "none" }, cpu)).toMatchObject({
      group_by: "device",
      shape: "total",
    });
    const asText = retype(board.spec.panels[0], "text", catalog as never);
    expect(asText.queries).toEqual([]);
    const back = retype(asText, "gauge", catalog as never);
    expect(back.queries[0]).toMatchObject({ metric: "cpu_pct", group_by: "none" });
  });
});
