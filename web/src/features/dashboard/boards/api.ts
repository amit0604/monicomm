import { request } from "../../../lib/api";

// Mirrors api/app/history/{catalog,query}.py and api/app/modules/dashboards/models.py.
export type Agg = "avg" | "min" | "max" | "sum" | "count" | "last";
export type GroupBy = "none" | "device" | "instance" | "severity" | "kind" | "type";
export type Unit = "percent" | "ms" | "bps" | "per_s" | "celsius" | "seconds" | "bool" | "count";
export type PanelType =
  | "timeseries"
  | "stat"
  | "gauge"
  | "bar"
  | "table"
  | "status"
  | "events"
  | "text";
export type TimeRange = "1h" | "6h" | "24h" | "7d" | "30d";
export type Sharing = "private" | "everyone";
export type RefreshS = 0 | 30 | 60 | 300;

export const PANEL_TYPES: PanelType[] = [
  "timeseries",
  "stat",
  "gauge",
  "bar",
  "table",
  "status",
  "events",
  "text",
];
export const QUERY_PANELS: ReadonlySet<PanelType> = new Set([
  "timeseries",
  "stat",
  "gauge",
  "bar",
  "table",
]);
export const TIME_RANGES: TimeRange[] = ["1h", "6h", "24h", "7d", "30d"];
export const RANGE_MS: Record<TimeRange, number> = {
  "1h": 3_600_000,
  "6h": 6 * 3_600_000,
  "24h": 24 * 3_600_000,
  "7d": 7 * 86_400_000,
  "30d": 30 * 86_400_000,
};
export const REFRESH_S: RefreshS[] = [0, 30, 60, 300];

export interface CatalogMetric {
  id: string;
  label: string;
  unit: Unit;
  instance: "none" | "interface" | "component";
  default_agg: Agg;
  aggs: Agg[];
  group_bys: GroupBy[];
  events: boolean;
}
export interface Catalog {
  metrics: CatalogMetric[];
  max_queries: number;
  max_series: number;
  raw_days: number;
  hourly_days: number;
}

export interface Filters {
  device_ids?: string[];
  sites?: string[];
  vendors?: string[];
  types?: string[];
  instances?: string[];
  severities?: string[];
  kinds?: string[];
  event_types?: string[];
}
export interface PanelQuery {
  metric: string;
  agg?: Agg | null;
  filters?: Filters;
  group_by: GroupBy;
  shape?: "series" | "total";
  top_n?: number;
}
export interface PanelOptions {
  warn?: number | null;
  crit?: number | null;
  lower_is_worse?: boolean;
  min?: number | null;
  max?: number | null;
  area?: boolean;
  stack?: boolean;
  text?: string;
  limit?: number;
  filters?: Filters;
}
export interface Panel {
  id: string;
  type: PanelType;
  title: string;
  x: number;
  y: number;
  w: number;
  h: number;
  queries: PanelQuery[];
  options: PanelOptions;
}
export interface Spec {
  schema_version: 1;
  time: TimeRange;
  refresh_s: RefreshS;
  panels: Panel[];
}
export interface BoardSummary {
  id: string;
  title: string;
  description: string;
  owner: string;
  sharing: Sharing;
  version: number;
  updated_at: string;
  updated_by: string;
  starred: boolean;
  can_edit: boolean;
}
export interface Board extends BoardSummary {
  spec: Spec;
}
export interface BoardList {
  can_create: boolean;
  items: BoardSummary[];
}
export interface BoardInput {
  title: string;
  description: string;
  sharing: Sharing;
  spec: Spec;
}

export interface Point {
  t: string;
  v: number | null;
}
export interface Series {
  name: string;
  group: string;
  points: Point[];
}
export interface Total {
  name: string;
  group: string;
  value: number | null;
}
export interface Result {
  metric: string;
  unit: Unit;
  agg: Agg;
  group_by: GroupBy;
  interval_s: number;
  resolution: "raw" | "hourly";
  series: Series[];
  totals: Total[];
}
export interface QueryResponse {
  source: "live" | "demo";
  from: string;
  to: string;
  results: Result[];
}

const BASE = "/api/v1/dashboards";
const json = (body: unknown) => JSON.stringify(body);

export const boardsApi = {
  catalog: () => request<Catalog>(`${BASE}/catalog`),
  list: () => request<BoardList>(BASE),
  get: (id: string) => request<Board>(`${BASE}/${encodeURIComponent(id)}`),
  create: (body: BoardInput) => request<Board>(BASE, { method: "POST", body: json(body) }),
  save: (id: string, body: BoardInput & { version: number }) =>
    request<Board>(`${BASE}/${encodeURIComponent(id)}`, { method: "PUT", body: json(body) }),
  remove: (id: string) => request<void>(`${BASE}/${encodeURIComponent(id)}`, { method: "DELETE" }),
  star: (id: string, on: boolean) =>
    request<void>(`${BASE}/${encodeURIComponent(id)}/star`, { method: on ? "PUT" : "DELETE" }),
  query: (range: TimeRange, queries: PanelQuery[], signal?: AbortSignal) => {
    const to = new Date();
    const from = new Date(to.getTime() - RANGE_MS[range]);
    return request<QueryResponse>(`${BASE}/query`, {
      method: "POST",
      body: json({ from: from.toISOString(), to: to.toISOString(), queries }),
      signal,
    });
  },
};

export const emptySpec = (): Spec => ({
  schema_version: 1,
  time: "24h",
  refresh_s: 0,
  panels: [],
});
