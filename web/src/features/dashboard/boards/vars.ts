import type { Device } from "../api";
import type { Filters, Panel, VarName } from "./api";

// Mirrors VAR_FIELDS in api/app/modules/dashboards/models.py.
export const VAR_NAMES: VarName[] = ["device", "site", "vendor", "type"];
export const VAR_FIELD = {
  device: "device_ids",
  site: "sites",
  vendor: "vendors",
  type: "types",
} as const satisfies Record<VarName, keyof Filters>;

export type VarValues = Partial<Record<VarName, string>>;

/** "$device" → the chosen device; with "all" chosen the token is dropped (no filter from it). */
export function resolveFilters(f: Filters | undefined, values: VarValues): Filters | undefined {
  if (!f) return f;
  let out: Filters | undefined;
  for (const name of VAR_NAMES) {
    const field = VAR_FIELD[name];
    const list = f[field];
    const token = `$${name}`;
    if (!list?.includes(token)) continue;
    const chosen = values[name] ?? "";
    out ??= { ...f };
    out[field] = [...new Set(list.flatMap((v) => (v !== token ? [v] : chosen ? [chosen] : [])))];
  }
  return out ?? f;
}

/** The panel as it is queried: variables replaced by what is chosen on the dashboard. */
export function resolvePanel(panel: Panel, values: VarValues): Panel {
  return {
    ...panel,
    queries: panel.queries.map((q) => ({ ...q, filters: resolveFilters(q.filters, values) ?? {} })),
    options: { ...panel.options, filters: resolveFilters(panel.options.filters, values) },
  };
}

/** The choices of a variable, from the Dashboard's device list: [value, label]. */
export function choicesFor(name: VarName, devices: Device[]): [string, string][] {
  if (name === "device")
    return devices
      .map((d): [string, string] => [d.id, d.name ?? d.ip])
      .sort((a, b) => a[1].localeCompare(b[1]));
  const key = name === "site" ? "site" : name === "vendor" ? "vendor" : "type";
  const values = [...new Set(devices.map((d) => d[key]).filter((v): v is string => !!v))];
  return values.sort((a, b) => a.localeCompare(b)).map((v) => [v, v]);
}

/** Values chosen in the address (…?device=demo-1), so a link opens the dashboard on one device. */
export function valuesFromHash(hash: string): VarValues {
  const query = hash.split("?")[1] ?? "";
  const params = new URLSearchParams(query);
  const out: VarValues = {};
  for (const name of VAR_NAMES) {
    const v = params.get(name);
    if (v) out[name] = v.slice(0, 200);
  }
  return out;
}
