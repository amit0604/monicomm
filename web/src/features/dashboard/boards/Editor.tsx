import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Button } from "../../../components/ui";
import type { Device } from "../api";
import { useText } from "../text";
import {
  PANEL_TYPES,
  QUERY_PANELS,
  type Agg,
  type Catalog,
  type CatalogMetric,
  type Filters,
  type GroupBy,
  type Panel,
  type PanelQuery,
  type PanelType,
  type VarName,
} from "./api";
import { PanelBody, usePanelData, type BoardContext } from "./Panels";
import { resolvePanel } from "./vars";
import type { ChartHandle } from "./Chart";

const SEVERITIES = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"];
const KINDS = ["syslog", "trap"];

/** Query shape and grouping that suit each panel type. */
export function adaptQuery(
  type: PanelType,
  q: PanelQuery,
  metric: CatalogMetric | undefined,
): PanelQuery {
  const total = type === "bar" || type === "table";
  let group_by = q.group_by;
  if ((type === "stat" || type === "gauge") && metric?.group_bys.includes("none"))
    group_by = "none";
  if (total && group_by === "none" && metric?.group_bys.includes("device")) group_by = "device";
  return { ...q, group_by, shape: total ? "total" : "series" };
}

export function retype(panel: Panel, type: PanelType, catalog: Catalog): Panel {
  const firstMetric = catalog.metrics[0];
  if (!QUERY_PANELS.has(type)) return { ...panel, type, queries: [] };
  const query = panel.queries[0] ?? { metric: firstMetric.id, group_by: "device" as GroupBy };
  const metric = catalog.metrics.find((m) => m.id === query.metric);
  return { ...panel, type, queries: [adaptQuery(type, query, metric)] };
}

function Field(props: { label: string; children: ReactNode; wide?: boolean }) {
  return (
    <label className={`field board-field${props.wide ? " board-field--wide" : ""}`}>
      <span>{props.label}</span>
      {props.children}
    </label>
  );
}

function Choices(props: {
  legend: string;
  options: string[];
  chosen: string[] | undefined;
  onChange: (next: string[]) => void;
  labelOf?: (value: string) => string;
}) {
  if (!props.options.length) return null;
  const chosen = new Set(props.chosen ?? []);
  return (
    <fieldset className="board-choices">
      <legend>{props.legend}</legend>
      {props.options.map((value) => (
        <label key={value} className="board-check">
          <input
            type="checkbox"
            checked={chosen.has(value)}
            onChange={(e) => {
              const next = new Set(chosen);
              if (e.target.checked) next.add(value);
              else next.delete(value);
              props.onChange([...next]);
            }}
          />
          {props.labelOf?.(value) ?? value}
        </label>
      ))}
    </fieldset>
  );
}

const uniq = (values: (string | null)[]) =>
  [...new Set(values.filter((v): v is string => !!v))].sort((a, b) => a.localeCompare(b));

function numberOrNull(value: string): number | null {
  if (value.trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function DeviceFilters(props: {
  filters: Filters;
  devices: Device[];
  variables: VarName[];
  onChange: (f: Filters) => void;
}) {
  const { t } = useText();
  const { filters: f, devices, onChange } = props;
  const has = (name: VarName) => props.variables.includes(name);
  /** "$site" first when the dashboard has that variable, so a panel can follow the drop-down. */
  const withVar = (name: VarName, options: string[]) =>
    has(name) ? [`$${name}`, ...options] : options;
  const varLabel = (value: string) =>
    value.startsWith("$")
      ? t("b_var_follow").replace("{name}", t(`b_var_${value.slice(1) as VarName}`))
      : value;
  return (
    <>
      <Field label={t("b_devices")} wide>
        <select
          multiple
          size={Math.min(Math.max(devices.length, 3), 6)}
          className="dash-field board-multi"
          value={f.device_ids ?? []}
          onChange={(e) =>
            onChange({ ...f, device_ids: [...e.target.selectedOptions].map((o) => o.value) })
          }
        >
          {has("device") && <option value="$device">{varLabel("$device")}</option>}
          {devices.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name ?? d.ip} ({d.ip})
            </option>
          ))}
        </select>
      </Field>
      <Choices
        legend={t("b_sites")}
        options={withVar("site", uniq(devices.map((d) => d.site)))}
        labelOf={varLabel}
        chosen={f.sites}
        onChange={(sites) => onChange({ ...f, sites })}
      />
      <Choices
        legend={t("b_vendors")}
        options={withVar("vendor", uniq(devices.map((d) => d.vendor)))}
        labelOf={varLabel}
        chosen={f.vendors}
        onChange={(vendors) => onChange({ ...f, vendors })}
      />
      <Choices
        legend={t("b_types")}
        options={withVar("type", uniq(devices.map((d) => d.type)))}
        labelOf={varLabel}
        chosen={f.types}
        onChange={(types) => onChange({ ...f, types })}
      />
    </>
  );
}

function EventFilters(props: { filters: Filters; onChange: (f: Filters) => void }) {
  const { t } = useText();
  const { filters: f, onChange } = props;
  return (
    <>
      <Choices
        legend={t("b_severities")}
        options={SEVERITIES}
        chosen={f.severities}
        onChange={(severities) => onChange({ ...f, severities })}
      />
      <Choices
        legend={t("b_kinds")}
        options={KINDS}
        chosen={f.kinds}
        onChange={(kinds) => onChange({ ...f, kinds })}
      />
    </>
  );
}

function Preview({ panel, ctx }: { panel: Panel; ctx: BoardContext }) {
  const { t } = useText();
  // the preview waits for typing to settle before it asks the server
  const [shown, setShown] = useState(panel);
  useEffect(() => {
    const timer = setTimeout(() => setShown(panel), 400);
    return () => clearTimeout(timer);
  }, [panel]);
  const resolved = resolvePanel(shown, ctx.values); // as it will be queried on the dashboard
  const data = usePanelData(resolved, ctx.range, ctx.tick);
  const handle = useRef<ChartHandle | null>(null);
  return (
    <section className="board-preview" aria-label={t("b_preview")}>
      <h3 className="board-panel__title">{shown.title || t("b_untitled_panel")}</h3>
      <div className="board-preview__body">
        <PanelBody panel={resolved} ctx={ctx} data={data} handle={handle} />
      </div>
    </section>
  );
}

/** The side drawer that edits one panel: type, query, display options, with a live preview. */
export function PanelEditor(props: {
  panel: Panel;
  catalog: Catalog;
  ctx: BoardContext;
  onApply: (panel: Panel) => void;
  onCancel: () => void;
}) {
  const { t } = useText();
  const { catalog, ctx } = props;
  const [draft, setDraft] = useState<Panel>(props.panel);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal?.();
  }, []);

  const query = draft.queries[0];
  const metric = useMemo(
    () => catalog.metrics.find((m) => m.id === query?.metric),
    [catalog, query?.metric],
  );
  const setQuery = (q: PanelQuery) =>
    setDraft((d) => ({
      ...d,
      queries: [
        adaptQuery(
          d.type,
          q,
          catalog.metrics.find((m) => m.id === q.metric),
        ),
      ],
    }));
  const setOption = (patch: Partial<Panel["options"]>) =>
    setDraft((d) => ({ ...d, options: { ...d.options, ...patch } }));
  const isQuery = QUERY_PANELS.has(draft.type);
  const total = draft.type === "bar" || draft.type === "table";

  return (
    <dialog
      ref={dialog}
      className="board-editor glass"
      aria-label={t("b_edit_panel")}
      onCancel={(e) => {
        e.preventDefault();
        props.onCancel();
      }}
    >
      <form
        className="board-editor__form"
        onSubmit={(e) => {
          e.preventDefault();
          props.onApply(draft);
        }}
      >
        <header className="board-editor__head">
          <h2 className="panel__title">{t("b_edit_panel")}</h2>
        </header>
        <div className="board-editor__scroll">
          <Preview panel={draft} ctx={ctx} />
          <div className="board-editor__grid">
            <Field label={t("b_panel_type")}>
              <select
                className="dash-field"
                value={draft.type}
                disabled={draft.type === "grafana"} // what it shows is chosen in Grafana
                onChange={(e) => setDraft((d) => retype(d, e.target.value as PanelType, catalog))}
              >
                {(draft.type === "grafana" ? ["grafana" as const] : PANEL_TYPES).map((type) => (
                  <option key={type} value={type}>
                    {t(`b_type_${type}`)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t("b_title")}>
              <input
                className="dash-field"
                maxLength={120}
                value={draft.title}
                onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
              />
            </Field>
          </div>

          {isQuery && query && (
            <fieldset className="board-section">
              <legend>{t("b_query")}</legend>
              <div className="board-editor__grid">
                <Field label={t("b_metric")}>
                  <select
                    className="dash-field"
                    value={query.metric}
                    onChange={(e) => {
                      const next = catalog.metrics.find((m) => m.id === e.target.value);
                      const group_by =
                        next && next.group_bys.includes(query.group_by) ? query.group_by : "device";
                      setQuery({
                        ...query,
                        metric: e.target.value,
                        agg: null,
                        group_by,
                        filters: {},
                      });
                    }}
                  >
                    {catalog.metrics.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t("b_agg")}>
                  <select
                    className="dash-field"
                    value={query.agg ?? ""}
                    onChange={(e) =>
                      setQuery({ ...query, agg: (e.target.value || null) as Agg | null })
                    }
                  >
                    <option value="">
                      {t("b_agg_default")} ({metric ? t(`b_agg_${metric.default_agg}`) : ""})
                    </option>
                    {metric?.aggs.map((a) => (
                      <option key={a} value={a}>
                        {t(`b_agg_${a}`)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t("b_group_by")}>
                  <select
                    className="dash-field"
                    value={query.group_by}
                    onChange={(e) => setQuery({ ...query, group_by: e.target.value as GroupBy })}
                  >
                    {metric?.group_bys.map((g) => (
                      <option key={g} value={g}>
                        {t(`b_group_${g}`)}
                      </option>
                    ))}
                  </select>
                </Field>
                {total && (
                  <Field label={t("b_top_n")}>
                    <input
                      type="number"
                      min={1}
                      max={50}
                      className="dash-field"
                      value={query.top_n ?? 10}
                      onChange={(e) =>
                        setQuery({
                          ...query,
                          top_n: Math.min(Math.max(Number(e.target.value) || 1, 1), 50),
                        })
                      }
                    />
                  </Field>
                )}
                {metric && metric.instance !== "none" && (
                  <Field
                    label={t(metric.instance === "interface" ? "b_interfaces" : "b_components")}
                  >
                    <input
                      className="dash-field"
                      placeholder={t("b_comma_list")}
                      value={(query.filters?.instances ?? []).join(", ")}
                      onChange={(e) =>
                        setQuery({
                          ...query,
                          filters: {
                            ...query.filters,
                            instances: e.target.value
                              .split(",")
                              .map((s) => s.trim())
                              .filter(Boolean)
                              .slice(0, 200),
                          },
                        })
                      }
                    />
                  </Field>
                )}
              </div>
              <DeviceFilters
                filters={query.filters ?? {}}
                devices={ctx.devices}
                variables={ctx.variables}
                onChange={(filters) => setQuery({ ...query, filters })}
              />
              {metric?.events && (
                <EventFilters
                  filters={query.filters ?? {}}
                  onChange={(filters) => setQuery({ ...query, filters })}
                />
              )}
            </fieldset>
          )}

          {(draft.type === "status" || draft.type === "events") && (
            <fieldset className="board-section">
              <legend>{t("b_show")}</legend>
              <DeviceFilters
                filters={draft.options.filters ?? {}}
                devices={ctx.devices}
                variables={ctx.variables}
                onChange={(filters) => setOption({ filters })}
              />
              {draft.type === "events" && (
                <>
                  <EventFilters
                    filters={draft.options.filters ?? {}}
                    onChange={(filters) => setOption({ filters })}
                  />
                  <Field label={t("b_rows")}>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      className="dash-field"
                      value={draft.options.limit ?? 20}
                      onChange={(e) =>
                        setOption({
                          limit: Math.min(Math.max(Number(e.target.value) || 1, 1), 100),
                        })
                      }
                    />
                  </Field>
                </>
              )}
            </fieldset>
          )}

          {draft.type === "text" && (
            <Field label={t("b_text")} wide>
              <textarea
                rows={6}
                maxLength={4000}
                value={draft.options.text ?? ""}
                onChange={(e) => setOption({ text: e.target.value })}
              />
            </Field>
          )}

          {isQuery && (
            <fieldset className="board-section">
              <legend>{t("b_display")}</legend>
              <div className="board-editor__grid">
                <Field label={t("b_warn_at")}>
                  <input
                    type="number"
                    step="any"
                    className="dash-field"
                    value={draft.options.warn ?? ""}
                    onChange={(e) => setOption({ warn: numberOrNull(e.target.value) })}
                  />
                </Field>
                <Field label={t("b_crit_at")}>
                  <input
                    type="number"
                    step="any"
                    className="dash-field"
                    value={draft.options.crit ?? ""}
                    onChange={(e) => setOption({ crit: numberOrNull(e.target.value) })}
                  />
                </Field>
                {draft.type === "gauge" && (
                  <>
                    <Field label={t("b_min")}>
                      <input
                        type="number"
                        step="any"
                        className="dash-field"
                        value={draft.options.min ?? ""}
                        onChange={(e) => setOption({ min: numberOrNull(e.target.value) })}
                      />
                    </Field>
                    <Field label={t("b_max")}>
                      <input
                        type="number"
                        step="any"
                        className="dash-field"
                        value={draft.options.max ?? ""}
                        onChange={(e) => setOption({ max: numberOrNull(e.target.value) })}
                      />
                    </Field>
                  </>
                )}
              </div>
              <label className="board-check">
                <input
                  type="checkbox"
                  checked={!!draft.options.lower_is_worse}
                  onChange={(e) => setOption({ lower_is_worse: e.target.checked })}
                />
                {t("b_lower_is_worse")}
              </label>
              {draft.type === "timeseries" && (
                <>
                  <label className="board-check">
                    <input
                      type="checkbox"
                      checked={!!draft.options.area}
                      onChange={(e) => setOption({ area: e.target.checked })}
                    />
                    {t("b_area")}
                  </label>
                  <label className="board-check">
                    <input
                      type="checkbox"
                      checked={!!draft.options.stack}
                      onChange={(e) => setOption({ stack: e.target.checked })}
                    />
                    {t("b_stack")}
                  </label>
                </>
              )}
            </fieldset>
          )}
        </div>
        <footer className="board-editor__foot">
          <Button onClick={props.onCancel}>{t("b_cancel")}</Button>
          <Button type="submit" variant="primary">
            {t("b_apply")}
          </Button>
        </footer>
      </form>
    </dialog>
  );
}
