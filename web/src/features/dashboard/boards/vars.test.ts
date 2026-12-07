import { describe, expect, it } from "vitest";
import type { Device } from "../api";
import type { Board, Panel } from "./api";
import { templateSpec, TEMPLATES } from "./templates";
import { fromExport, ImportError, toExport } from "./transfer";
import { choicesFor, resolvePanel, valuesFromHash } from "./vars";

const dev = (id: string, name: string, ip: string, site = "HQ"): Device =>
  ({ id, name, ip, site, vendor: "Cisco", type: "router" }) as Device;

const panel = (filters: Panel["options"]["filters"], device_ids?: string[]): Panel => ({
  id: "p",
  type: "timeseries",
  title: "CPU",
  x: 0,
  y: 0,
  w: 6,
  h: 4,
  queries: [{ metric: "cpu_pct", group_by: "device", filters: { device_ids } }],
  options: { filters },
});

describe("variables", () => {
  it("puts the chosen value in, and drops the token for all", () => {
    const p = panel({ sites: ["$site", "Lab"] }, ["$device", "x"]);
    const one = resolvePanel(p, { device: "d1", site: "HQ" });
    expect(one.queries[0].filters?.device_ids).toEqual(["d1", "x"]);
    expect(one.options.filters?.sites).toEqual(["HQ", "Lab"]);
    const all = resolvePanel(p, {});
    expect(all.queries[0].filters?.device_ids).toEqual(["x"]);
    expect(all.options.filters?.sites).toEqual(["Lab"]);
    expect(p.queries[0].filters?.device_ids).toEqual(["$device", "x"]); // the saved panel stays
  });

  it("lists choices and reads them from a link", () => {
    const devices = [dev("b", "core-2", "10.0.0.2", "Lab"), dev("a", "core-1", "10.0.0.1")];
    expect(choicesFor("device", devices)).toEqual([
      ["a", "core-1"],
      ["b", "core-2"],
    ]);
    expect(choicesFor("site", devices)).toEqual([
      ["HQ", "HQ"],
      ["Lab", "Lab"],
    ]);
    expect(valuesFromHash("#/dashboard/boards/x?device=a&site=HQ&nope=1")).toEqual({
      device: "a",
      site: "HQ",
    });
  });
});

describe("templates", () => {
  it("fit the grid and use only declared variables", () => {
    for (const id of TEMPLATES) {
      const spec = templateSpec(id, (k) => k);
      const names = new Set((spec.variables ?? []).map((v) => `$${v.name}`));
      const ids = spec.panels.map((p) => p.id);
      expect(new Set(ids).size).toBe(ids.length);
      for (const p of spec.panels) {
        expect(p.x + p.w).toBeLessThanOrEqual(12);
        const used = [...p.queries.map((q) => q.filters ?? {}), p.options.filters ?? {}]
          .flatMap((f) => f.device_ids ?? [])
          .filter((v) => v.startsWith("$"));
        used.forEach((v) => expect(names.has(v)).toBe(true));
      }
    }
  });
});

describe("export and import", () => {
  const here = [dev("site-a-1", "core-1", "10.0.0.1")];
  const board = {
    title: "Core",
    description: "",
    spec: {
      schema_version: 1,
      time: "24h",
      refresh_s: 0,
      variables: [{ name: "device", value: "old-2" }],
      panels: [
        { ...panel(undefined, ["old-1", "$device"]), id: "a" },
        { ...panel({ device_ids: ["old-2"] }), id: "b", type: "status", queries: [] },
      ],
    },
  } as unknown as Board;
  const there = [dev("old-1", "core-1", "10.0.0.1"), dev("old-2", "edge-9", "10.9.9.9")];

  it("matches devices by IP or name, and marks panels whose devices are all missing", () => {
    const file = JSON.stringify(toExport(board, there));
    const { input, missing } = fromExport(file, here, "device missing");
    expect(missing).toEqual(["edge-9"]);
    expect(input.sharing).toBe("private");
    const [a, b] = input.spec.panels;
    expect(a.queries[0].filters?.device_ids).toEqual(["site-a-1", "$device"]);
    expect(a.title).toBe("CPU");
    expect(b.options.filters?.device_ids).toEqual(["old-2"]); // matches nothing here: stays empty
    expect(b.title).toBe("CPU (device missing)");
    expect(input.spec.variables).toEqual([{ name: "device", value: "" }]);
  });

  it("refuses files that are not an export", () => {
    expect(() => fromExport("{", here, "x")).toThrow(ImportError);
    expect(() => fromExport('{"kind":"other"}', here, "x")).toThrow(ImportError);
    expect(() =>
      fromExport('{"kind":"monicomm-dashboard","version":9,"spec":{"panels":[]}}', here, "x"),
    ).toThrow(ImportError);
  });
});
