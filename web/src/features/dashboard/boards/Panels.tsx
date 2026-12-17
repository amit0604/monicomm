import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowDownUp,
  Copy,
  Download,
  ExternalLink,
  Image,
  Maximize2,
  MoreHorizontal,
  Pencil,
  Trash2,
} from "lucide-react";
import { ApiError } from "../../../lib/api";
import { usePolled } from "../../../lib/usePolled";
import { EmptyState, ErrorState, Skeleton, StatusPill } from "../../../components/ui";
import type { Device, DeviceList, EventList, NetworkEvent } from "../api";
import { DeviceStatusPill, SeverityPill } from "../parts";
import { useText } from "../text";
import {
  boardsApi,
  QUERY_PANELS,
  type Filters,
  type VarName,
  type Panel,
  type QueryResponse,
  type TimeRange,
} from "./api";
import type { VarValues } from "./vars";
import { Chart, type ChartHandle } from "./Chart";
import { GrafanaBody } from "./grafana";
import { download, downloadText, fileName, formatValue, latest, statusFor, toCsv } from "./format";

/** What every panel of one dashboard shares: the time range, a refresh tick, the device list. */
export interface BoardContext {
  range: TimeRange;
  tick: number;
  devices: Device[];
  onDevice: (id: string) => void;
  variables: VarName[]; // the dashboard's variables, offered as filters in the editor
  values: VarValues; // what is chosen in them now
}

interface PanelData {
  data: QueryResponse | null;
  error: string | null;
}

/** Runs a panel's queries; again when they, the range or the refresh tick change. */
export function usePanelData(panel: Panel, range: TimeRange, tick: number): PanelData {
  const [state, setState] = useState<PanelData>({ data: null, error: null });
  const key = JSON.stringify(panel.queries);
  useEffect(() => {
    if (!QUERY_PANELS.has(panel.type) || !panel.queries.length) return;
    const abort = new AbortController();
    boardsApi
      .query(range, JSON.parse(key), abort.signal)
      .then((data) => setState({ data, error: null }))
      .catch((err: unknown) => {
        if (abort.signal.aborted) return;
        const detail = err instanceof ApiError ? (err.detail ?? String(err.status)) : "network";
        setState((s) => ({ data: s.data, error: detail }));
      });
    return () => abort.abort();
  }, [key, range, tick, panel.type, panel.queries.length]);
  return state;
}

/** Device id for a series group ("10.0.0.1" or "10.0.0.1|Gi0/1"), when the device is known. */
export function deviceFor(group: string, devices: Device[]): string | null {
  const ip = group.split("|")[0];
  return devices.find((d) => d.ip === ip)?.id ?? null;
}

function matches(device: Device, f: Filters | undefined): boolean {
  if (!f) return true;
  const has = (list: string[] | undefined, value: string | null) =>
    !list?.length || (value !== null && list.some((v) => v.toLowerCase() === value.toLowerCase()));
  return (
    (!f.device_ids?.length || f.device_ids.includes(device.id)) &&
    has(f.sites, device.site) &&
    has(f.vendors, device.vendor) &&
    has(f.types, device.type)
  );
}

function useWords() {
  const { t } = useText();
  return useMemo(() => ({ up: t("b_up"), down: t("b_down") }), [t]);
}

function QueryBody({
  panel,
  ctx,
  data,
  handle,
  large,
}: {
  panel: Panel;
  ctx: BoardContext;
  data: PanelData;
  handle: React.RefObject<ChartHandle | null>;
  large?: boolean;
}) {
  const { t } = useText();
  const words = useWords();
  const [sortBy, setSortBy] = useState<"name" | "value">("value");
  if (data.error && !data.data) {
    const message =
      data.error === "history_unavailable" ? t("b_history_unavailable") : t("b_query_failed");
    return <ErrorState message={message} />;
  }
  if (!data.data) return <Skeleton rows={large ? 6 : 3} label={t("b_loading")} />;
  const result = data.data.results[0];
  const empty = !result || (!result.series.length && !result.totals.length);
  if (empty) return <EmptyState title={t("b_no_data")} body={t("b_no_data_body")} />;
  const pick = (group: string) => {
    const id = deviceFor(group, ctx.devices);
    if (id) ctx.onDevice(id);
  };
  const label = panel.title || t("b_untitled_panel");
  const fmt = (v: number | null) => formatValue(result.unit, v, words);
  const thresholds = panel.options.warn != null || panel.options.crit != null;

  if (panel.type === "stat" || panel.type === "gauge") {
    const value = latest(result);
    const status = statusFor(value, panel.options);
    return (
      <div className={`board-stat board-stat--${panel.type}`}>
        {panel.type === "gauge" ? (
          <Chart
            kind="gauge"
            result={result}
            options={panel.options}
            value={value}
            words={words}
            label={`${label}: ${fmt(value)}`}
            handle={handle}
          />
        ) : (
          <span className="board-stat__value num">{fmt(value)}</span>
        )}
        {thresholds && <StatusPill status={status} label={t(`b_status_${status}`)} />}
        {panel.type === "stat" && result.series.length > 0 && (
          <div className="board-stat__spark">
            <Chart
              kind="sparkline"
              result={{ ...result, series: result.series.slice(0, 1) }}
              options={panel.options}
              words={words}
              label={label}
              handle={handle}
            />
          </div>
        )}
      </div>
    );
  }

  if (panel.type === "table") {
    const rows = [...result.totals].sort((a, b) =>
      sortBy === "name"
        ? a.name.localeCompare(b.name)
        : (b.value ?? -Infinity) - (a.value ?? -Infinity),
    );
    return (
      <div className="table-wrap board-table">
        <table className="table">
          <thead>
            <tr>
              {(["name", "value"] as const).map((col) => (
                <th
                  key={col}
                  aria-sort={
                    sortBy === col ? (col === "name" ? "ascending" : "descending") : undefined
                  }
                >
                  <button type="button" className="board-sort" onClick={() => setSortBy(col)}>
                    {t(col === "name" ? "b_col_name" : "b_col_value")}
                    <ArrowDownUp size={12} aria-hidden="true" />
                  </button>
                </th>
              ))}
              {thresholds && <th>{t("b_col_status")}</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const id = deviceFor(row.group, ctx.devices);
              const status = statusFor(row.value, panel.options);
              return (
                <tr
                  key={row.group}
                  className={id ? "table__row" : undefined}
                  onClick={id ? () => ctx.onDevice(id) : undefined}
                >
                  <td>
                    {id ? (
                      <button type="button" className="link" onClick={() => ctx.onDevice(id)}>
                        {row.name}
                      </button>
                    ) : (
                      row.name
                    )}
                  </td>
                  <td className="num">{fmt(row.value)}</td>
                  {thresholds && (
                    <td>
                      <StatusPill status={status} label={t(`b_status_${status}`)} />
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <Chart
      kind={panel.type === "bar" ? "bar" : "timeseries"}
      result={result}
      options={panel.options}
      words={words}
      label={label}
      onPick={pick}
      handle={handle}
    />
  );
}

function StatusBody({ panel, ctx }: { panel: Panel; ctx: BoardContext }) {
  const { t } = useText();
  const shown = ctx.devices.filter((d) => matches(d, panel.options.filters));
  if (!shown.length) return <EmptyState title={t("b_no_devices")} />;
  return (
    <ul className="board-status">
      {shown.map((d) => (
        <li key={d.id}>
          <button type="button" className="board-status__tile" onClick={() => ctx.onDevice(d.id)}>
            <span className="board-status__name">{d.name ?? d.ip}</span>
            <DeviceStatusPill status={d.status} />
          </button>
        </li>
      ))}
    </ul>
  );
}

const acceptEvents = (body: unknown) => Array.isArray((body as EventList | null)?.items);

function EventsBody({ panel, ctx }: { panel: Panel; ctx: BoardContext }) {
  const { t, relative, absolute } = useText();
  const loaded = usePolled<EventList>("/api/v1/dashboard/events", acceptEvents);
  const f = panel.options.filters ?? {};
  const scoped =
    f.device_ids?.length || f.sites?.length || f.vendors?.length || f.types?.length
      ? new Set(ctx.devices.filter((d) => matches(d, f)).map((d) => d.id))
      : null;
  const keep = (e: NetworkEvent) =>
    (!f.kinds?.length || f.kinds.includes(e.kind)) &&
    (!f.severities?.length || (e.severity !== null && f.severities.includes(e.severity))) &&
    (!scoped || (e.device_id !== null && scoped.has(e.device_id)));
  if (loaded.error !== null && !loaded.data) return <ErrorState message={t("b_query_failed")} />;
  if (!loaded.data) return <Skeleton rows={3} label={t("b_loading")} />;
  const items = loaded.data.items.filter(keep).slice(0, panel.options.limit ?? 20);
  if (!items.length) return <EmptyState title={t("b_no_events")} />;
  return (
    <ul className="board-events">
      {items.map((e) => (
        <li key={e.id} className="board-events__item">
          <SeverityPill group={e.severity_group} />
          <span className="muted nowrap" title={absolute(e.received_at)}>
            {relative(e.received_at)}
          </span>
          {e.device_id ? (
            <button type="button" className="link" onClick={() => ctx.onDevice(e.device_id!)}>
              {e.device_name ?? e.source_ip}
            </button>
          ) : (
            <span>{e.device_name ?? e.source_ip}</span>
          )}
          <span className="board-events__message">{e.message}</span>
        </li>
      ))}
    </ul>
  );
}

export function PanelBody(props: {
  panel: Panel;
  ctx: BoardContext;
  data: PanelData;
  handle: React.RefObject<ChartHandle | null>;
  large?: boolean;
}) {
  const { panel, ctx } = props;
  switch (panel.type) {
    case "status":
      return <StatusBody panel={panel} ctx={ctx} />;
    case "events":
      return <EventsBody panel={panel} ctx={ctx} />;
    case "grafana":
      return <GrafanaBody panel={panel} range={ctx.range} tick={ctx.tick} />;
    case "text":
      // plain text only: React escapes it, and nothing is parsed as HTML or Markdown
      return <p className="board-text">{panel.options.text}</p>;
    default:
      return <QueryBody {...props} />;
  }
}

export interface PanelActions {
  onEdit?: () => void;
  onDuplicate?: () => void;
  onRemove?: () => void;
}

/** A "⋯" button that opens a small role=menu list (arrow keys move, Escape closes). */
export function Menu({
  label,
  children,
  large,
}: {
  label: string;
  children: (close: () => void) => ReactNode;
  /** Full-size button, for the dashboard's own bar (panels use the small one). */
  large?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    box.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus();
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const items = [...(box.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const next = (at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[next]?.focus();
  };
  return (
    <div className="board-menu" ref={box}>
      <button
        type="button"
        className={large ? "btn btn--secondary btn--icon" : "btn btn--ghost btn--sm btn--icon"}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="board-menu__list glass" role="menu" onKeyDown={onKey}>
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

export function Item(props: {
  icon: ReactNode;
  label: string;
  onClick: () => void;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={`board-menu__item${props.danger ? " board-menu__item--danger" : ""}`}
      onClick={props.onClick}
    >
      {props.icon}
      {props.label}
    </button>
  );
}

/** One panel on the grid: title, menu ("⋯") and body. Also used, larger, in the full-screen view. */
export function PanelFrame(props: {
  panel: Panel;
  ctx: BoardContext;
  actions: PanelActions;
  editing: boolean;
}) {
  const { t } = useText();
  const { panel, ctx, actions, editing } = props;
  const data = usePanelData(panel, ctx.range, ctx.tick);
  const handle = useRef<ChartHandle | null>(null);
  const fullHandle = useRef<ChartHandle | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [full, setFull] = useState(false);
  const title = panel.title || t("b_untitled_panel");
  const isChart = ["timeseries", "bar", "gauge", "stat"].includes(panel.type);
  const device =
    panel.queries[0]?.filters?.device_ids?.length === 1
      ? panel.queries[0].filters.device_ids[0]
      : panel.options.filters?.device_ids?.length === 1
        ? panel.options.filters.device_ids[0]
        : null;

  useEffect(() => {
    if (full) dialog.current?.showModal?.();
  }, [full]);

  const png = () => {
    const chart = handle.current;
    if (!chart) return;
    const background = getComputedStyle(document.documentElement)
      .getPropertyValue("--surface")
      .trim();
    download(
      fileName(title, "png"),
      chart.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: background }),
    );
  };

  return (
    <section
      // a panel from Grafana shows its own title: ours would only take room from the value
      className={`board-panel glass${panel.type === "grafana" && !editing ? " board-panel--grafana" : ""}`}
      aria-label={title}
    >
      <header className={`board-panel__head${editing ? " board-panel__drag" : ""}`}>
        <h3 className="board-panel__title" title={title}>
          {title}
        </h3>
        {data.data?.source === "demo" && <span className="tag tag--muted">DEMO</span>}
        <Menu label={t("b_panel_menu")}>
          {(close) => {
            const run = (fn: () => void) => () => {
              close();
              fn();
            };
            return (
              <>
                <Item
                  icon={<Maximize2 size={14} aria-hidden="true" />}
                  label={t("b_full_screen")}
                  onClick={run(() => setFull(true))}
                />
                {actions.onEdit && (
                  <Item
                    icon={<Pencil size={14} aria-hidden="true" />}
                    label={t("b_edit_panel")}
                    onClick={run(actions.onEdit)}
                  />
                )}
                {actions.onDuplicate && (
                  <Item
                    icon={<Copy size={14} aria-hidden="true" />}
                    label={t("b_duplicate")}
                    onClick={run(actions.onDuplicate)}
                  />
                )}
                {QUERY_PANELS.has(panel.type) && data.data && (
                  <Item
                    icon={<Download size={14} aria-hidden="true" />}
                    label={t("b_export_csv")}
                    onClick={run(() =>
                      downloadText(
                        fileName(title, "csv"),
                        toCsv(data.data!.results),
                        "text/csv;charset=utf-8",
                      ),
                    )}
                  />
                )}
                {isChart && panel.type !== "stat" && data.data && (
                  <Item
                    icon={<Image size={14} aria-hidden="true" />}
                    label={t("b_save_png")}
                    onClick={run(png)}
                  />
                )}
                {device && (
                  <Item
                    icon={<ExternalLink size={14} aria-hidden="true" />}
                    label={t("b_open_device")}
                    onClick={run(() => ctx.onDevice(device))}
                  />
                )}
                {actions.onRemove && (
                  <Item
                    icon={<Trash2 size={14} aria-hidden="true" />}
                    label={t("b_remove")}
                    onClick={run(actions.onRemove)}
                    danger
                  />
                )}
              </>
            );
          }}
        </Menu>
      </header>
      <div className="board-panel__body">
        <PanelBody panel={panel} ctx={ctx} data={data} handle={handle} />
      </div>
      {full && (
        <dialog
          ref={dialog}
          className="board-full glass"
          aria-label={title}
          onClose={() => setFull(false)}
        >
          <header className="board-panel__head">
            <h3 className="board-panel__title">{title}</h3>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={() => dialog.current?.close()}
            >
              {t("b_close")}
            </button>
          </header>
          <div className="board-full__body">
            <PanelBody panel={panel} ctx={ctx} data={data} handle={fullHandle} large />
          </div>
        </dialog>
      )}
    </section>
  );
}

const acceptDevices = (body: unknown) => Array.isArray((body as DeviceList | null)?.items);

/** The Dashboard's device list, for drill-down, the status grid and the editor's filters. */
export function useDevices(): Device[] {
  const loaded = usePolled<DeviceList>("/api/v1/dashboard/devices", acceptDevices);
  return loaded.data?.items ?? [];
}
