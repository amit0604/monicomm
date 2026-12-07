import type { Status } from "../../../components/ui";
import type { PanelOptions, Result, Unit } from "./api";

function scaled(value: number, steps: [number, string][], suffix: string): string {
  for (const [size, prefix] of steps) {
    if (Math.abs(value) >= size) return `${trim(value / size)} ${prefix}${suffix}`;
  }
  return `${trim(value)} ${suffix}`;
}

function trim(value: number): string {
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return Number(value.toFixed(digits)).toString();
}

const BITS: [number, string][] = [
  [1e9, "G"],
  [1e6, "M"],
  [1e3, "k"],
];

function duration(seconds: number): string {
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

/** A value with its unit, for labels, tooltips and tables. `bool` takes the words to use. */
export function formatValue(
  unit: Unit,
  value: number | null | undefined,
  words: { up: string; down: string } = { up: "Up", down: "Down" },
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  switch (unit) {
    case "percent":
      return `${trim(value)}%`;
    case "ms":
      return `${trim(value)} ms`;
    case "bps":
      return scaled(value, BITS, "bit/s");
    case "per_s":
      return `${trim(value)}/s`;
    case "celsius":
      return `${trim(value)} °C`;
    case "seconds":
      return duration(value);
    case "bool":
      return value >= 0.5 ? words.up : words.down;
    case "count":
      return trim(value);
  }
}

/** Thresholds → status (always shown with an icon and text, PROJECT.md 6A). */
export function statusFor(value: number | null | undefined, options: PanelOptions): Status {
  if (value === null || value === undefined) return "neutral";
  const { warn, crit, lower_is_worse: lower } = options;
  const past = (limit: number | null | undefined) =>
    limit !== null && limit !== undefined && (lower ? value <= limit : value >= limit);
  if (past(crit)) return "critical";
  if (past(warn)) return "warning";
  return warn === null || warn === undefined ? "info" : "ok";
}

/** The last value of the first series, or the first total: what a stat or gauge panel shows. */
export function latest(result: Result | undefined): number | null {
  if (!result) return null;
  if (result.totals.length) return result.totals[0].value;
  const points = result.series[0]?.points ?? [];
  for (let i = points.length - 1; i >= 0; i--) {
    if (points[i].v !== null) return points[i].v;
  }
  return null;
}

function cell(value: string | number | null): string {
  const text = value === null ? "" : String(value);
  // Quote everything, and defuse spreadsheet formulas in names (CSV injection).
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return `"${safe.replace(/"/g, '""')}"`;
}

/** The panel's data as CSV: one row per point (series) or per group (totals). */
export function toCsv(results: Result[]): string {
  const rows: (string | number | null)[][] = [["metric", "series", "time", "value"]];
  for (const r of results) {
    for (const s of r.series) {
      for (const p of s.points) rows.push([r.metric, s.name, p.t, p.v]);
    }
    for (const t of r.totals) rows.push([r.metric, t.name, "", t.value]);
  }
  return rows.map((row) => row.map(cell).join(",")).join("\r\n") + "\r\n";
}

export function download(name: string, href: string): void {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.click();
}

export function downloadText(name: string, text: string, type: string): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  download(name, url);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const fileName = (title: string, ext: string) =>
  `${(title || "panel").replace(/[^\p{L}\p{N}_-]+/gu, "-").slice(0, 60)}.${ext}`;

/** A design token's current value, for libraries that need a real color (ECharts). */
export function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export const CHART_TOKENS = Array.from({ length: 8 }, (_, i) => `--chart-${i + 1}`);

/** Everyone, shared with some people / groups / teams, or private: the words for the sharing. */
export const sharingKey = (b: { sharing: string; shared: boolean }) =>
  b.sharing === "everyone"
    ? ("b_sharing_everyone" as const)
    : b.shared
      ? ("b_sharing_shared" as const)
      : ("b_sharing_private" as const);
