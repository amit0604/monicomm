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
  | "text"
  | "grafana"; // shown from the site's Grafana (made only by a Grafana import)
export type TimeRange = "15m" | "1h" | "6h" | "24h" | "7d" | "30d";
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
export const TIME_RANGES: TimeRange[] = ["15m", "1h", "6h", "24h", "7d", "30d"];
export const RANGE_MS: Record<TimeRange, number> = {
  "15m": 15 * 60_000,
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
  grafana?: GrafanaPanelRef | null;
}
/** Which Grafana panel a "grafana" panel embeds (/d-solo/<uid>/<slug>?panelId=…). */
export interface GrafanaPanelRef {
  uid: string;
  panel_id: number;
  slug: string;
  org_id: number;
}
/** A Grafana panel an import left out, and why (a reason code). */
export interface GrafanaSkipped {
  title: string;
  type: string;
  reason: string;
}
/** Where an imported dashboard came from. */
export interface GrafanaSource {
  uid: string;
  title: string;
  version: number | null;
  imported_at: string;
  native: number;
  embedded: number;
  skipped: GrafanaSkipped[];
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
export type VarName = "device" | "site" | "vendor" | "type";
export interface Variable {
  name: VarName;
  value: string; // the default choice; "" = all
}
export interface Spec {
  schema_version: 1;
  time: TimeRange;
  refresh_s: RefreshS;
  variables?: Variable[];
  panels: Panel[];
  grafana?: GrafanaSource | null; // set when imported from Grafana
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
  /** Hidden from this user's list (per user, like a star). */
  archived?: boolean;
  can_edit: boolean;
  can_share: boolean; // owner or admin: may change who sees it
  shared: boolean; // shared with a person, group or team
  grafana_uid?: string | null; // imported from this Grafana dashboard
}
export type ShareKind = "user" | "group" | "team";
export interface ShareInput {
  kind: ShareKind;
  value: string; // user name, group name or DN, team id
  can_edit: boolean;
}
export interface Share extends ShareInput {
  label: string;
}
export interface TeamName {
  id: string;
  name: string;
}
export interface Board extends BoardSummary {
  spec: Spec;
  shares: Share[]; // only for those who can share
}
export interface BoardList {
  can_create: boolean;
  items: BoardSummary[];
}
export interface BoardInput {
  title: string;
  description: string;
  sharing?: Sharing; // left out on save: who sees it changes only through share()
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
  share: (id: string, sharing: Sharing, shares: ShareInput[]) =>
    request<Board>(`${BASE}/${encodeURIComponent(id)}/shares`, {
      method: "PUT",
      body: json({ sharing, shares }),
    }),
  teams: () => request<TeamName[]>(`${BASE}/teams`),
  star: (id: string, on: boolean) =>
    request<void>(`${BASE}/${encodeURIComponent(id)}/star`, { method: on ? "PUT" : "DELETE" }),
  archive: (id: string, on: boolean) =>
    request<void>(`${BASE}/${encodeURIComponent(id)}/archive`, {
      method: on ? "PUT" : "DELETE",
    }),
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

// Mirrors api/app/modules/dashboards/grafana_router.py
export interface GrafanaStatus {
  connected: boolean;
  embed_url: string | null; // null: panels from Grafana can't be shown
  /** Grafana's address for this browser, also when its panels can't be shown here. */
  grafana_url?: string | null;
  /** Why they can't: Monicomm's MONICOMM_GRAFANA_FRAME_SRC, or Grafana's allow_embedding. */
  embed_blocked?: "frame_src" | "grafana" | null;
  origin?: string;
}
export interface GrafanaDashboard {
  uid: string;
  title: string;
  folder: string;
  tags: string[];
  imported: { id: string; title: string }[];
}
export interface GrafanaImport {
  dashboard: Board;
  native: number;
  embedded: number;
  skipped: GrafanaSkipped[];
  missing_devices: string[];
  updated: boolean;
}
export type GrafanaImportInput = (
  | { dashboard: Record<string, unknown>; uid?: undefined }
  | { uid: string; dashboard?: undefined }
) & { replace?: string; new?: boolean };

const GRAFANA = `${BASE}/grafana`;
export const grafanaApi = {
  status: () => request<GrafanaStatus>(GRAFANA),
  search: (q: string) =>
    request<{ items: GrafanaDashboard[] }>(`${GRAFANA}/search?q=${encodeURIComponent(q)}`),
  import: (body: GrafanaImportInput) =>
    request<GrafanaImport>(`${GRAFANA}/import`, { method: "POST", body: json(body) }),
};

export const emptySpec = (): Spec => ({
  schema_version: 1,
  time: "24h",
  refresh_s: 0,
  panels: [],
});
