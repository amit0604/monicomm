import type { Panel, PanelQuery, PanelType, Spec } from "./api";

// Starter dashboards (plans/team-dashboards/plan.md). Each is an ordinary spec the user then owns and
// changes; nothing links it back to the template. Titles are written in the user's language.
export type TemplateId = "blank" | "network" | "device" | "interfaces" | "events";
export const TEMPLATES: TemplateId[] = ["blank", "network", "device", "interfaces", "events"];

type Words = (key: string) => string;

let n = 0;
function panel(
  type: PanelType,
  title: string,
  at: [x: number, y: number, w: number, h: number],
  queries: PanelQuery[] = [],
  options: Panel["options"] = {},
): Panel {
  const [x, y, w, h] = at;
  n += 1;
  return { id: `${type}-${n}`, type, title, x, y, w, h, queries, options };
}

const device = { device_ids: ["$device"] };
const series = (metric: string, group_by: PanelQuery["group_by"], filters = {}): PanelQuery => ({
  metric,
  group_by,
  shape: "series",
  filters,
});
const total = (metric: string, group_by: PanelQuery["group_by"], filters = {}): PanelQuery => ({
  metric,
  group_by,
  shape: "total",
  top_n: 10,
  filters,
});
const CPU = { warn: 70, crit: 90 };

export function templateSpec(id: TemplateId, w: Words): Spec {
  n = 0;
  const base: Spec = { schema_version: 1, time: "24h", refresh_s: 60, variables: [], panels: [] };
  switch (id) {
    case "blank":
      return { ...base, refresh_s: 0 };
    case "network":
      return {
        ...base,
        panels: [
          panel("status", w("tp_devices"), [0, 0, 12, 5]),
          panel("timeseries", w("tp_ping"), [0, 5, 6, 7], [series("ping_rtt_ms", "device")]),
          panel("timeseries", w("tp_loss"), [6, 5, 6, 7], [series("ping_loss_pct", "device")], {
            warn: 1,
            crit: 5,
          }),
          panel("bar", w("tp_top_cpu"), [0, 12, 6, 7], [total("cpu_pct", "device")], CPU),
          panel("events", w("tp_events"), [6, 12, 6, 7], [], { limit: 20 }),
        ],
      };
    case "device":
      return {
        ...base,
        variables: [{ name: "device", value: "" }],
        panels: [
          panel("stat", w("tp_cpu"), [0, 0, 3, 4], [series("cpu_pct", "none", device)], CPU),
          panel("gauge", w("tp_memory"), [3, 0, 3, 4], [series("memory_pct", "none", device)], {
            warn: 80,
            crit: 95,
          }),
          panel(
            "stat",
            w("tp_temperature"),
            [6, 0, 3, 4],
            [series("temperature_c", "none", device)],
            { warn: 60, crit: 75 },
          ),
          panel("stat", w("tp_uptime"), [9, 0, 3, 4], [series("uptime_s", "none", device)]),
          panel(
            "timeseries",
            w("tp_cpu"),
            [0, 4, 6, 7],
            [series("cpu_pct", "instance", device)],
            CPU,
          ),
          panel(
            "timeseries",
            w("tp_ping"),
            [6, 4, 6, 7],
            [series("ping_rtt_ms", "device", device)],
          ),
          panel("events", w("tp_events"), [0, 11, 12, 6], [], { limit: 20, filters: device }),
        ],
      };
    case "interfaces":
      return {
        ...base,
        variables: [{ name: "device", value: "" }],
        panels: [
          panel("timeseries", w("tp_in"), [0, 0, 6, 7], [series("if_in_bps", "instance", device)]),
          panel(
            "timeseries",
            w("tp_out"),
            [6, 0, 6, 7],
            [series("if_out_bps", "instance", device)],
          ),
          panel("bar", w("tp_util"), [0, 7, 6, 7], [total("if_in_util_pct", "instance", device)], {
            warn: 70,
            crit: 90,
          }),
          panel(
            "table",
            w("tp_errors"),
            [6, 7, 6, 7],
            [total("if_in_errors_ps", "instance", device)],
            {
              warn: 1,
              crit: 10,
            },
          ),
        ],
      };
    case "events":
      return {
        ...base,
        panels: [
          panel("timeseries", w("tp_events_kind"), [0, 0, 6, 6], [series("events", "kind")]),
          panel("bar", w("tp_events_severity"), [6, 0, 6, 6], [total("events", "severity")]),
          panel("bar", w("tp_events_device"), [0, 6, 6, 7], [total("events", "device")]),
          panel("events", w("tp_events"), [6, 6, 6, 7], [], { limit: 30 }),
        ],
      };
  }
}
