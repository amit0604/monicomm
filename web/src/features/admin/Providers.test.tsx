import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../i18n";
import { Providers } from "./Providers";

const json = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status });
const recent = new Date().toISOString();

const COLLECTORS = {
  collectors: [
    { id: "moni-snmp-01", name: "SNMP VM", kind: "snmp" },
    { id: "moni-syslog-01", name: "Syslog VM", kind: "syslog" },
  ],
  unknown: [],
  ingest: true,
  filtering: true,
};
const DEVICES = {
  devices: [{ id: "d1", name: "old-router", ip: "10.0.5.5" }],
};
const CHECKMK = {
  id: "a1b2c3d4e5f6",
  name: "Checkmk",
  type: "checkmk",
  relays: ["192.168.108.30"],
  collector: "moni-syslog-01",
  notes: "",
  enabled: true,
  mappings: [],
  last_seen: recent,
  events: 40,
  health: "ok",
  hosts: 3,
  unmatched: [{ ip: "192.0.2.2", hostname: "rtr-legacy", last_seen: recent, events: 2 }],
  unmatched_total: 1,
};

let providers: unknown[];
let failAdd: string | null;
const calls: { url: string; method: string; body: unknown }[] = [];
const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
  const method = init?.method ?? "GET";
  const body = init?.body ? JSON.parse(String(init.body)) : null;
  calls.push({ url, method, body });
  if (url.endsWith("/collectors")) return json(COLLECTORS);
  if (url.endsWith("/devices")) return json(DEVICES);
  if (url.endsWith("/providers") && method === "POST")
    return failAdd ? json({ detail: failAdd }, 409) : json({ ...CHECKMK, ...body }, 201);
  if (url.endsWith("/providers")) return json({ providers, ingest: true });
  if (url.endsWith("/mappings")) return json({ ...CHECKMK, ...body, unmatched: [] });
  if (url.endsWith(`/providers/${CHECKMK.id}`) && method === "PUT")
    return json({ ...CHECKMK, ...body });
  return json({}, 404);
});

beforeEach(() => {
  localStorage.setItem("lang", "en");
  providers = [CHECKMK];
  failAdd = null;
  calls.length = 0;
  fetchMock.mockClear();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const show = () =>
  render(
    <I18nProvider>
      <Providers version={0} />
    </I18nProvider>,
  );
const last = (method: string) => [...calls].reverse().find((c) => c.method === method);

describe("Providers", () => {
  it("lists a provider with its relays, collector, data and unmatched hosts", async () => {
    show();
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Checkmk", { selector: "bdi" })).toBeInTheDocument();
    expect(within(table).getByText("192.168.108.30")).toBeInTheDocument();
    expect(await within(table).findByText("Syslog VM")).toBeInTheDocument();
    expect(within(table).getByText("Receiving")).toBeInTheDocument();
    expect(within(table).getByText("3 hosts, 1 not matched")).toBeInTheDocument();
  });

  it("edits a provider in a form under its row; Esc closes it and focus goes back", async () => {
    show();
    const pencil = await screen.findByRole("button", { name: "Edit Checkmk" });
    pencil.focus();
    fireEvent.click(pencil);
    const form = screen.getByRole("form", { name: "Edit Checkmk" });
    expect(form.closest("tr")?.previousElementSibling).toHaveTextContent("Checkmk");
    expect(within(form).getByLabelText("Name")).toHaveFocus();
    expect(within(form).getByLabelText("Relay addresses")).toHaveValue("192.168.108.30");
    fireEvent.keyDown(form, { key: "Escape" });
    expect(screen.queryByRole("form", { name: "Edit Checkmk" })).toBeNull();
    expect(pencil).toHaveFocus();

    fireEvent.click(pencil);
    const again = screen.getByRole("form", { name: "Edit Checkmk" });
    fireEvent.change(within(again).getByLabelText("Relay addresses"), {
      target: { value: "192.168.108.30, 192.168.108.31" },
    });
    fireEvent.click(within(again).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Edit Checkmk" })).toBeNull());
    const put = [...calls].reverse().find((c) => c.method === "PUT");
    expect(put).toMatchObject({
      url: `/api/v1/admin/providers/${CHECKMK.id}`,
      body: { name: "Checkmk", relays: ["192.168.108.30", "192.168.108.31"] },
    });
  });

  it("adds a provider with only syslog collectors to choose from", async () => {
    providers = [];
    show();
    expect(await screen.findByText("No providers yet")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Add a provider" });
    const collector = within(form).getByLabelText("Syslog collector");
    await waitFor(() =>
      expect(
        within(collector)
          .getAllByRole("option")
          .map((o) => o.textContent),
      ).toEqual(["No collector yet", "Syslog VM"]),
    );
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Checkmk" } });
    fireEvent.change(within(form).getByLabelText("Relay addresses"), {
      target: { value: "192.168.108.30, 192.168.108.31" },
    });
    fireEvent.change(collector, { target: { value: "moni-syslog-01" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add" }));
    expect(await screen.findByText(/Provider added/)).toBeInTheDocument();
    expect(last("POST")?.body).toEqual({
      name: "Checkmk",
      type: "checkmk",
      relays: ["192.168.108.30", "192.168.108.31"],
      collector: "moni-syslog-01",
      notes: "",
      enabled: true,
    });
  });

  it("says when a relay address belongs to another provider", async () => {
    failAdd = "relay_in_use";
    show();
    const form = await screen.findByRole("form", { name: "Add a provider" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Again" } });
    fireEvent.change(within(form).getByLabelText("Relay addresses"), {
      target: { value: "192.168.108.30" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Another provider already has that relay address.",
    );
  });

  it("maps a host the identity rule couldn't match to a device", async () => {
    show();
    const hosts = await screen.findByRole("region", { name: "Hosts from Checkmk" });
    const map = within(hosts).getByRole("button", { name: "Map" });
    expect(map).toBeDisabled();
    const select = within(hosts).getByLabelText("Device for rtr-legacy");
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(2));
    fireEvent.change(select, { target: { value: "d1" } });
    fireEvent.click(map);
    await waitFor(() =>
      expect(last("PUT")).toEqual({
        url: "/api/v1/admin/providers/a1b2c3d4e5f6/mappings",
        method: "PUT",
        body: { mappings: [{ host: "rtr-legacy", device_id: "d1" }] },
      }),
    );
  });
});
