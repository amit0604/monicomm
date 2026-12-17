import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../../i18n";
import type { Board, GrafanaImport, Panel } from "./api";
import Boards, { isGrafana } from "./Boards";
import { embedSrc, GrafanaBody, GrafanaImportInfo, resetGrafanaStatus } from "./grafana";

vi.mock("./Chart", () => ({
  Chart: (p: { label: string }) => <div role="img" aria-label={p.label} />,
}));

const ID = "22222222-2222-2222-2222-222222222222";
const ref = { uid: "core-net-01", panel_id: 7, slug: "core-network", org_id: 1 };
const grafanaPanel: Panel = {
  id: "g7",
  type: "grafana",
  title: "Traffic by application",
  x: 0,
  y: 0,
  w: 6,
  h: 6,
  queries: [],
  options: { grafana: ref },
};
const imported: Board = {
  id: ID,
  title: "Core network (Grafana)",
  description: "",
  owner: "local",
  sharing: "private",
  version: 1,
  updated_at: new Date().toISOString(),
  updated_by: "local",
  starred: false,
  can_edit: true,
  can_share: true,
  shared: false,
  grafana_uid: "core-net-01",
  shares: [],
  spec: {
    schema_version: 1,
    time: "6h",
    refresh_s: 0,
    panels: [grafanaPanel],
    grafana: {
      uid: "core-net-01",
      title: "Core network",
      version: 7,
      imported_at: new Date().toISOString(),
      native: 8,
      embedded: 3,
      skipped: [{ title: "Grafana news", type: "news", reason: "no_panel_id" }],
    },
  },
};
const result: GrafanaImport = {
  dashboard: imported,
  native: 8,
  embedded: 3,
  skipped: imported.spec.grafana!.skipped,
  missing_devices: [],
  updated: false,
};

let embedUrl: string | null = "https://grafana.noc.local";
let imports: Record<string, unknown>[] = [];
let alreadyImported = false;
let blocked: "frame_src" | "grafana" | null = null;

function respond(url: string, init?: RequestInit): Response {
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  if (url.endsWith("/api/v1/dashboards/grafana"))
    return blocked
      ? json({
          connected: true,
          embed_url: null,
          grafana_url: "https://grafana.noc.local",
          embed_blocked: blocked,
          origin: "https://grafana.noc.local",
        })
      : json({ connected: embedUrl !== null, embed_url: embedUrl });
  if (url.includes("/grafana/search"))
    return json({
      items: [
        { uid: "core-net-01", title: "Core network", folder: "NOC", tags: [], imported: [] },
        {
          uid: "wan",
          title: "WAN",
          folder: "",
          tags: [],
          imported: [{ id: ID, title: "WAN" }],
        },
      ],
    });
  if (url.endsWith("/grafana/import")) {
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    imports.push(body);
    if (alreadyImported && !body.replace && !body.new)
      return json(
        { detail: { code: "already_imported", id: ID, title: "Core network", can_edit: true } },
        409,
      );
    return json({ ...result, updated: Boolean(body.replace) });
  }
  if (url.endsWith("/api/v1/dashboards"))
    return json({ can_create: true, items: [{ ...imported }] });
  if (url.endsWith("/api/v1/dashboard/devices"))
    return json({ source: "demo", total: 0, ping_warn_ms: 200, vendors: [], items: [] });
  if (url.includes(`/api/v1/dashboards/${ID}`)) return json(imported);
  if (url.endsWith("/catalog")) return json({ metrics: [], max_queries: 10, max_series: 8 });
  return json({ detail: "not_found" }, 404);
}

HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
  this.open = true;
};

beforeEach(() => {
  embedUrl = "https://grafana.noc.local";
  imports = [];
  alreadyImported = false;
  blocked = null;
  resetGrafanaStatus();
  window.location.hash = "#/dashboard/boards";
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => Promise.resolve(respond(url, init))),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete document.documentElement.dataset.theme;
});

const wrap = (ui: React.ReactNode) => render(<I18nProvider>{ui}</I18nProvider>);

describe("Grafana panels", () => {
  it("builds the panel embed address for the range and theme", () => {
    expect(embedSrc("https://grafana.noc.local/", ref, "24h", true)).toBe(
      "https://grafana.noc.local/d-solo/core-net-01/core-network?orgId=1&panelId=7&from=now-24h&to=now&theme=dark&hideLogo=true&kiosk=true",
    );
    expect(embedSrc("http://g:3000", { ...ref, slug: "" }, "15m", false)).toContain(
      "/d-solo/core-net-01/_?",
    );
  });

  it("shows the panel from Grafana in a sandboxed frame", async () => {
    wrap(<GrafanaBody panel={grafanaPanel} range="6h" tick={0} />);
    const frame = await screen.findByTitle("Traffic by application");
    expect(frame.tagName).toBe("IFRAME");
    expect(frame.getAttribute("src")).toContain("panelId=7&from=now-6h");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts allow-same-origin allow-popups");
  });

  it("says what to set when the browser would refuse the frame, with a link to Grafana", async () => {
    blocked = "frame_src";
    wrap(<GrafanaBody panel={grafanaPanel} range="6h" tick={0} />);
    expect(
      await screen.findByText(/MONICOMM_GRAFANA_FRAME_SRC=https:\/\/grafana.noc.local/),
    ).toBeTruthy();
    const link = screen.getByRole("link", { name: "Open in Grafana" });
    expect(link.getAttribute("href")).toBe(
      "https://grafana.noc.local/d/core-net-01/core-network?orgId=1&viewPanel=7&from=now-6h&to=now",
    );
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("says when Grafana itself doesn't allow embedding", async () => {
    blocked = "grafana";
    wrap(<GrafanaBody panel={grafanaPanel} range="6h" tick={0} />);
    expect(await screen.findByText(/allow_embedding = true/)).toBeTruthy();
  });

  it("says why when Grafana isn't set up", async () => {
    embedUrl = null;
    wrap(<GrafanaBody panel={grafanaPanel} range="6h" tick={0} />);
    expect(await screen.findByText("Shown from Grafana")).toBeTruthy();
    expect(screen.getByText(/Admin > Data sources to show it here/)).toBeTruthy();
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("lists what the import left out", () => {
    wrap(<GrafanaImportInfo source={imported.spec.grafana!} />);
    expect(screen.getByText(/Imported from Grafana: Core network/)).toBeTruthy();
    expect(screen.getByText("8 drawn by Monicomm")).toBeTruthy();
    expect(screen.getByText("1 not imported")).toBeTruthy();
    expect(screen.getByText(/the panel has no id/)).toBeTruthy();
  });
});

describe("Grafana import", () => {
  it("tells a Grafana JSON from a Monicomm export", () => {
    expect(isGrafana({ panels: [] })).toBe(true);
    expect(isGrafana({ dashboard: { panels: [] }, meta: {} })).toBe(true);
    expect(isGrafana({ rows: [] })).toBe(true);
    expect(isGrafana({ kind: "monicomm-dashboard", spec: { panels: [] } })).toBe(false);
    expect(isGrafana([])).toBe(false);
    expect(isGrafana(null)).toBe(false);
  });

  async function upload(raw: unknown) {
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    const text = JSON.stringify(raw);
    const file = new File([text], "core.json", { type: "application/json" });
    Object.assign(file, { text: () => Promise.resolve(text) }); // jsdom's File has no text()
    fireEvent.change(input, { target: { files: [file] } });
  }

  it("imports a Grafana file and opens it", async () => {
    wrap(<Boards onDevice={() => {}} ask={() => true} />);
    await screen.findByText("Core network (Grafana)");
    expect(screen.getByText("Grafana")).toBeTruthy(); // the list marks imported dashboards
    await upload({ uid: "core-net-01", title: "Core network", panels: [] });
    await waitFor(() => expect(imports).toHaveLength(1));
    expect(imports[0]).toEqual({
      dashboard: { uid: "core-net-01", title: "Core network", panels: [] },
    });
    expect(await screen.findByText(/Imported from Grafana/)).toBeTruthy(); // opened
  });

  it("asks before updating an earlier import, or adds another", async () => {
    alreadyImported = true;
    const answers = [false, true]; // not update: import as another one
    const ask = vi.fn(() => answers.shift() ?? false);
    wrap(<Boards onDevice={() => {}} ask={ask} />);
    await screen.findByText("Core network (Grafana)");
    await upload({ uid: "core-net-01", panels: [] });
    await waitFor(() => expect(imports).toHaveLength(2));
    expect(ask).toHaveBeenCalledTimes(2);
    expect(imports[1]).toMatchObject({ new: true });
  });

  it("picks dashboards from the connected Grafana", async () => {
    wrap(<Boards onDevice={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "From Grafana" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /WAN/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Core network/ }));
    expect(screen.getByText("Imported before: will be updated")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Import (2)" }));
    await waitFor(() => expect(imports).toHaveLength(2));
    expect(imports).toEqual([{ uid: "core-net-01" }, { uid: "wan", replace: ID }]);
  });

  it("offers no Grafana picker without a connection", async () => {
    embedUrl = null;
    wrap(<Boards onDevice={() => {}} />);
    await screen.findByText("Core network (Grafana)");
    expect(screen.queryByRole("button", { name: "From Grafana" })).toBeNull();
  });
});
