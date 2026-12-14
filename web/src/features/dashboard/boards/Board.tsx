import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import ReactGridLayout, {
  useContainerWidth,
  verticalCompactor,
  type Layout,
} from "react-grid-layout";
import "react-grid-layout/css/styles.css";
import "react-resizable/css/styles.css";
import { toast } from "sonner";
import {
  Archive,
  ArchiveRestore,
  ArrowLeft,
  Copy,
  Download,
  LogOut,
  Pencil,
  Plus,
  RefreshCw,
  RotateCw,
  Save,
  Share2,
  Star,
  Trash2,
  Tv,
  X,
} from "lucide-react";
import { ApiError } from "../../../lib/api";
import { Button, EmptyState, ErrorState, Skeleton } from "../../../components/ui";
import { useText } from "../text";
import {
  boardsApi,
  grafanaApi,
  REFRESH_S,
  TIME_RANGES,
  type Board as BoardData,
  type Catalog,
  type Filters,
  type Panel,
  type RefreshS,
  type Spec,
  type TimeRange,
  type Variable,
  type VarName,
} from "./api";
import { PanelEditor, retype } from "./Editor";
import { Item, Menu, PanelFrame, useDevices, type BoardContext } from "./Panels";
import { downloadText, fileName, sharingKey } from "./format";
import { setTimeRange, useTimeRange } from "../../../lib/timeRange";
import { toExport } from "./transfer";
import {
  choicesFor,
  resolvePanel,
  VAR_FIELD,
  VAR_NAMES,
  valuesFromHash,
  type VarValues,
} from "./vars";
import { ShareDialog } from "./Share";
import { GrafanaImportInfo, importSummary, useGrafanaStatus } from "./grafana";

const ROW_PX = 40;
const newId = () => Math.random().toString(36).slice(2, 10);

interface Draft {
  title: string;
  description: string;
  spec: Spec;
}

const draftOf = (b: BoardData): Draft => ({
  title: b.title,
  description: b.description,
  spec: structuredClone(b.spec),
});

function withoutVariable(spec: Spec, name: VarName): Spec {
  const token = `$${name}`;
  const field = VAR_FIELD[name];
  const clean = (f: Filters | undefined): Filters | undefined =>
    f?.[field] ? { ...f, [field]: f[field].filter((v) => v !== token) } : f;
  return {
    ...spec,
    variables: (spec.variables ?? []).filter((v) => v.name !== name),
    panels: spec.panels.map((p) => ({
      ...p,
      queries: p.queries.map((q) => ({ ...q, filters: clean(q.filters) })),
      options: { ...p.options, filters: clean(p.options.filters) },
    })),
  };
}

/** Below the lowest panel, full width on narrow grids. */
function placeNew(panels: Panel[]): Pick<Panel, "x" | "y" | "w" | "h"> {
  const bottom = panels.reduce((max, p) => Math.max(max, p.y + p.h), 0);
  return { x: 0, y: bottom, w: 6, h: 6 };
}

/** The panel grid. Mounted only once the dashboard has loaded, so it measures its real width. */
function Grid(props: {
  layout: Layout;
  editing: boolean;
  onLayout: (layout: Layout) => void;
  children: ReactNode;
}) {
  const { width, containerRef, mounted } = useContainerWidth();
  return (
    <div ref={containerRef}>
      {mounted && (
        <ReactGridLayout
          width={width}
          layout={props.layout}
          gridConfig={{ cols: 12, rowHeight: ROW_PX, margin: [12, 12], containerPadding: [0, 0] }}
          dragConfig={{
            enabled: props.editing,
            handle: ".board-panel__drag",
            cancel: "button, .board-menu",
          }}
          resizeConfig={{ enabled: props.editing }}
          compactor={verticalCompactor}
          onLayoutChange={props.onLayout}
        >
          {props.children}
        </ReactGridLayout>
      )}
    </div>
  );
}

interface Conflict {
  version: number;
  updated_by: string;
}

export function Board(props: {
  id: string;
  canCreate: boolean;
  onBack: () => void;
  onOpen: (id: string) => void;
  onDevice: (id: string) => void;
  /** Wall-screen view: full screen, dark, no navigation or edit controls. */
  kiosk?: boolean;
  onKiosk?: () => void;
  onExitKiosk?: () => void;
}) {
  const { t, relative } = useText();
  const [board, setBoard] = useState<BoardData | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState<{ panel: Panel; isNew: boolean } | null>(null);
  // the top bar's range: changing either one changes both (lib/timeRange)
  const range = useTimeRange();
  const setRange = setTimeRange;
  const [values, setValues] = useState<VarValues>({});
  const [refresh, setRefresh] = useState<RefreshS>(0);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [sharing, setSharing] = useState(false);
  const devices = useDevices();
  const grafana = useGrafanaStatus();

  const load = useCallback(() => {
    setError(null);
    boardsApi
      .get(props.id)
      .then((b) => {
        setBoard(b);
        setTimeRange(b.spec.time);
        setValues({
          ...Object.fromEntries((b.spec.variables ?? []).map((v) => [v.name, v.value])),
          ...valuesFromHash(window.location.hash),
        });
        setRefresh(b.spec.refresh_s);
        setConflict(null);
      })
      .catch((err: unknown) => setError(err instanceof ApiError ? err.status : 0));
  }, [props.id]);

  useEffect(load, [load]);
  useEffect(() => {
    boardsApi.catalog().then(setCatalog, () => setCatalog(null));
  }, []);
  useEffect(() => {
    if (!refresh) return;
    const timer = setInterval(() => setTick((n) => n + 1), refresh * 1000);
    return () => clearInterval(timer);
  }, [refresh]);

  const spec = draft?.spec ?? board?.spec;
  const variables = useMemo(() => (spec?.variables ?? []).map((v) => v.name), [spec]);
  const ctx: BoardContext = useMemo(
    () => ({ range, tick, devices, onDevice: props.onDevice, variables, values }),
    [range, tick, devices, props.onDevice, variables, values],
  );
  // the wall screen is always dark (PROJECT.md 6A); the user's theme comes back on leaving it
  useEffect(() => {
    if (!props.kiosk) return;
    const root = document.documentElement;
    const before = root.dataset.theme;
    root.dataset.theme = "dark";
    return () => {
      if (before === undefined) delete root.dataset.theme;
      else root.dataset.theme = before;
    };
  }, [props.kiosk]);
  const layout: Layout = useMemo(
    () =>
      (spec?.panels ?? []).map((p) => ({
        i: p.id,
        x: p.x,
        y: p.y,
        w: p.w,
        h: p.h,
        minW: 2,
        minH: 2,
      })),
    [spec],
  );

  if (error !== null) {
    if (error === 404) return <EmptyState title={t("b_not_found")} body={t("b_not_found_body")} />;
    const message = error === 503 ? t("b_db_unavailable") : t("b_load_failed");
    return <ErrorState message={message} onRetry={load} retryLabel={t("b_retry")} />;
  }
  if (!board || !spec) return <Skeleton rows={6} label={t("b_loading")} />;

  const patchSpec = (patch: Partial<Spec>) =>
    setDraft((d) => (d ? { ...d, spec: { ...d.spec, ...patch } } : d));
  const setPanels = (fn: (panels: Panel[]) => Panel[]) =>
    setDraft((d) => (d ? { ...d, spec: { ...d.spec, panels: fn(d.spec.panels) } } : d));

  const onLayout = (next: Layout) => {
    if (!draft) return;
    const at = new Map(next.map((l) => [l.i, l]));
    const moved = draft.spec.panels.some((p) => {
      const l = at.get(p.id);
      return l && (l.x !== p.x || l.y !== p.y || l.w !== p.w || l.h !== p.h);
    });
    if (!moved) return;
    setPanels((panels) =>
      panels.map((p) => {
        const l = at.get(p.id);
        return l ? { ...p, x: l.x, y: l.y, w: l.w, h: l.h } : p;
      }),
    );
  };

  const save = async (asCopy = false) => {
    if (!draft) return;
    setBusy(true);
    try {
      const body = { ...draft, title: draft.title.trim() || t("b_untitled") };
      if (asCopy) {
        const copy = await boardsApi.create({
          ...body,
          sharing: "private",
          title: `${body.title} ${t("b_copy_suffix")}`,
        });
        setDraft(null);
        toast.success(t("b_saved_copy"));
        props.onOpen(copy.id);
        return;
      }
      const saved = await boardsApi.save(board.id, { ...body, version: board.version });
      setBoard(saved);
      setDraft(null);
      setConflict(null);
      toast.success(t("b_saved"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const detail = await boardsApi.get(board.id).catch(() => null);
        setConflict({
          version: detail?.version ?? board.version + 1,
          updated_by: detail?.updated_by ?? "?",
        });
      } else {
        toast.error(
          err instanceof ApiError && err.status === 422 ? t("b_invalid") : t("b_save_failed"),
        );
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(t("b_confirm_delete").replace("{title}", board.title))) return;
    try {
      await boardsApi.remove(board.id);
      toast.success(t("b_deleted"));
      props.onBack();
    } catch {
      toast.error(t("b_delete_failed"));
    }
  };

  // Archive is per user: it only hides this dashboard from your own list.
  /** Import its Grafana dashboard again, over this one (who sees it stays the same). */
  const updateFromGrafana = async () => {
    if (!board.grafana_uid) return;
    try {
      const result = await grafanaApi.import({ uid: board.grafana_uid, replace: board.id });
      setBoard(result.dashboard);
      setTimeRange(result.dashboard.spec.time);
      toast.success(importSummary(result, t));
    } catch {
      toast.error(t("b_grafana_update_failed"));
    }
  };

  const toggleArchive = async () => {
    const on = !board.archived;
    try {
      await boardsApi.archive(board.id, on);
      if (on) {
        toast.success(t("b_archived_toast"));
        props.onBack();
      } else {
        setBoard({ ...board, archived: false });
        toast.success(t("b_unarchived_toast"));
      }
    } catch {
      toast.error(t("b_save_failed"));
    }
  };

  const toggleStar = async () => {
    try {
      await boardsApi.star(board.id, !board.starred);
      setBoard({ ...board, starred: !board.starred });
    } catch {
      toast.error(t("b_save_failed"));
    }
  };

  const addPanel = () => {
    if (!catalog) return;
    const base: Panel = {
      id: newId(),
      type: "timeseries",
      title: "",
      ...placeNew(spec.panels),
      queries: [],
      options: {},
    };
    setEditing({ panel: retype(base, "timeseries", catalog), isNew: true });
  };

  const actionsFor = (panel: Panel) =>
    draft
      ? {
          onEdit: catalog ? () => setEditing({ panel, isNew: false }) : undefined,
          onDuplicate: () =>
            setPanels((panels) => [
              ...panels,
              {
                ...structuredClone(panel),
                id: newId(),
                ...placeNew(panels),
                w: panel.w,
                h: panel.h,
              },
            ]),
          onRemove: () => setPanels((panels) => panels.filter((p) => p.id !== panel.id)),
        }
      : board.can_edit && catalog
        ? {
            onEdit: () => {
              setDraft(draftOf(board));
              setEditing({ panel, isNew: false });
            },
          }
        : {};

  const starLabel = board.starred ? t("b_unstar") : t("b_star");

  const varSelects = variables.map((name) => (
    <label key={name} className="board-inline board-var">
      <span>{t(`b_var_${name}`)}</span>
      <select
        className="dash-field"
        value={values[name] ?? ""}
        onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
      >
        <option value="">{t("b_var_all")}</option>
        {choicesFor(name, devices).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </label>
  ));

  const toggleVariable = (name: VarName, on: boolean) =>
    setDraft((d) => {
      if (!d) return d;
      if (!on) return { ...d, spec: withoutVariable(d.spec, name) };
      const added: Variable[] = [...(d.spec.variables ?? []), { name, value: "" }];
      added.sort((a, b) => VAR_NAMES.indexOf(a.name) - VAR_NAMES.indexOf(b.name));
      return { ...d, spec: { ...d.spec, variables: added } };
    });

  const exportFile = () =>
    downloadText(
      fileName(board.title, "json"),
      JSON.stringify(toExport(board, devices), null, 2) + "\n",
      "application/json",
    );

  const panelsShown = spec.panels.map((panel) => (
    <div key={panel.id}>
      <PanelFrame
        panel={resolvePanel(panel, values)}
        ctx={ctx}
        actions={actionsFor(panel)}
        editing={!!draft}
      />
    </div>
  ));

  if (props.kiosk)
    return (
      <div className="board-kiosk" role="region" aria-label={board.title}>
        <div className="board-kiosk__bar">
          <h2 className="dash__title">{board.title}</h2>
          {varSelects}
          <span className="push muted">{t(`b_range_${range}`)}</span>
          <Button variant="ghost" onClick={props.onExitKiosk}>
            <LogOut size={16} aria-hidden="true" />
            {t("b_kiosk_exit")}
          </Button>
        </div>
        {spec.panels.length > 0 && (
          <Grid layout={layout} editing={false} onLayout={onLayout}>
            {panelsShown}
          </Grid>
        )}
      </div>
    );

  return (
    <div className="board">
      <div className="dash__bar board__bar">
        <Button variant="ghost" onClick={props.onBack}>
          <ArrowLeft size={16} aria-hidden="true" />
          {t("b_all_dashboards")}
        </Button>
        {draft ? (
          <input
            className="dash-field board__title-input"
            aria-label={t("b_title")}
            maxLength={120}
            value={draft.title}
            onChange={(e) => setDraft({ ...draft, title: e.target.value })}
          />
        ) : (
          <h2 className="dash__title">{board.title}</h2>
        )}
        <Button
          iconOnly
          variant="ghost"
          aria-label={starLabel}
          title={starLabel}
          aria-pressed={board.starred}
          onClick={toggleStar}
        >
          <Star
            size={16}
            aria-hidden="true"
            className={board.starred ? "board-star--on" : undefined}
          />
        </Button>
        <span className="push board__controls">
          {varSelects}
          <label className="board-inline">
            <span className="visually-hidden">{t("b_time_range")}</span>
            <select
              className="dash-field"
              value={range}
              onChange={(e) => {
                const next = e.target.value as TimeRange;
                setRange(next);
                if (draft) patchSpec({ time: next });
              }}
            >
              {TIME_RANGES.map((r) => (
                <option key={r} value={r}>
                  {t(`b_range_${r}`)}
                </option>
              ))}
            </select>
          </label>
          <label className="board-inline">
            <span className="visually-hidden">{t("b_auto_refresh")}</span>
            <select
              className="dash-field"
              value={refresh}
              onChange={(e) => {
                const next = Number(e.target.value) as RefreshS;
                setRefresh(next);
                if (draft) patchSpec({ refresh_s: next });
              }}
            >
              {REFRESH_S.map((r) => (
                <option key={r} value={r}>
                  {t(`b_refresh_${r}`)}
                </option>
              ))}
            </select>
          </label>
          <Button
            iconOnly
            aria-label={t("b_reload")}
            title={t("b_reload")}
            onClick={() => setTick((n) => n + 1)}
          >
            <RotateCw size={16} aria-hidden="true" />
          </Button>
          {draft ? (
            <>
              <Button onClick={addPanel} disabled={!catalog}>
                <Plus size={16} aria-hidden="true" />
                {t("b_add_panel")}
              </Button>
              <Button onClick={() => setDraft(null)}>
                <X size={16} aria-hidden="true" />
                {t("b_cancel")}
              </Button>
              <Button variant="primary" onClick={() => void save()} disabled={busy}>
                <Save size={16} aria-hidden="true" />
                {t("b_save")}
              </Button>
            </>
          ) : (
            <>
              {props.canCreate && (
                <Button
                  onClick={() =>
                    void boardsApi
                      .create({
                        ...draftOf(board),
                        sharing: "private",
                        title: `${board.title} ${t("b_copy_suffix")}`,
                      })
                      .then(
                        (c) => props.onOpen(c.id),
                        () => toast.error(t("b_save_failed")),
                      )
                  }
                >
                  <Copy size={16} aria-hidden="true" />
                  {t("b_duplicate")}
                </Button>
              )}
              {board.can_share && (
                <Button onClick={() => setSharing(true)}>
                  <Share2 size={16} aria-hidden="true" />
                  {t("b_share")}
                </Button>
              )}
              {board.can_edit && (
                <Button onClick={() => setDraft(draftOf(board))}>
                  <Pencil size={16} aria-hidden="true" />
                  {t("b_edit")}
                </Button>
              )}
              <Menu label={t("b_more")} large>
                {(close) => (
                  <>
                    <Item
                      icon={<Download size={16} aria-hidden="true" />}
                      label={t("b_export")}
                      onClick={() => {
                        close();
                        exportFile();
                      }}
                    />
                    {board.can_edit && board.grafana_uid && grafana?.connected && (
                      <Item
                        icon={<RefreshCw size={16} aria-hidden="true" />}
                        label={t("b_grafana_update")}
                        onClick={() => {
                          close();
                          void updateFromGrafana();
                        }}
                      />
                    )}
                    {props.onKiosk && (
                      <Item
                        icon={<Tv size={16} aria-hidden="true" />}
                        label={t("b_kiosk")}
                        onClick={() => {
                          close();
                          props.onKiosk?.();
                        }}
                      />
                    )}
                    <Item
                      icon={
                        board.archived ? (
                          <ArchiveRestore size={16} aria-hidden="true" />
                        ) : (
                          <Archive size={16} aria-hidden="true" />
                        )
                      }
                      label={board.archived ? t("b_unarchive") : t("b_archive")}
                      onClick={() => {
                        close();
                        void toggleArchive();
                      }}
                    />
                    {board.can_share && (
                      <Item
                        danger
                        icon={<Trash2 size={16} aria-hidden="true" />}
                        label={t("b_delete")}
                        onClick={() => {
                          close();
                          void remove();
                        }}
                      />
                    )}
                  </>
                )}
              </Menu>
            </>
          )}
        </span>
      </div>

      {draft ? (
        <div className="board__settings glass">
          <label className="field board-field--wide">
            <span>{t("b_description")}</span>
            <input
              className="dash-field"
              maxLength={500}
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </label>
          <fieldset className="board-choices board-field--wide">
            <legend>{t("b_variables")}</legend>
            {VAR_NAMES.map((name) => (
              <label key={name} className="board-check">
                <input
                  type="checkbox"
                  checked={variables.includes(name)}
                  onChange={(e) => toggleVariable(name, e.target.checked)}
                />
                {t(`b_var_${name}`)}
              </label>
            ))}
          </fieldset>
          <p className="muted board__hint">{t("b_edit_hint")}</p>
        </div>
      ) : (
        <p className="muted board__meta">
          {board.description && <span>{board.description} · </span>}
          {t("b_owner")} <bdi>{board.owner}</bdi> · {t(sharingKey(board))} · {t("b_updated")}{" "}
          {relative(board.updated_at)}
          {board.archived && <> · {t("b_archived")}</>}
        </p>
      )}
      {!draft && board.spec.grafana && <GrafanaImportInfo source={board.spec.grafana} />}

      {sharing && (
        <ShareDialog
          board={board}
          onClose={() => setSharing(false)}
          onSaved={(saved) => {
            setBoard(saved);
            setSharing(false);
          }}
        />
      )}

      {conflict && (
        <div className="banner board__conflict" role="alert">
          <span>
            {t("b_conflict")
              .replace("{user}", conflict.updated_by)
              .replace("{version}", String(conflict.version))}
          </span>
          <Button
            onClick={() => {
              setDraft(null);
              load();
            }}
          >
            {t("b_reload_latest")}
          </Button>
          <Button variant="primary" onClick={() => void save(true)} disabled={busy}>
            {t("b_save_copy")}
          </Button>
        </div>
      )}

      <div className={`board__grid${draft ? " board__grid--editing" : ""}`}>
        {spec.panels.length === 0 ? (
          <EmptyState
            title={t("b_empty_board")}
            body={board.can_edit ? t("b_empty_board_body") : undefined}
          >
            {board.can_edit && (
              <Button
                variant="primary"
                disabled={!catalog}
                onClick={() => {
                  if (!draft) setDraft(draftOf(board));
                  addPanel();
                }}
              >
                <Plus size={16} aria-hidden="true" />
                {t("b_add_panel")}
              </Button>
            )}
          </EmptyState>
        ) : (
          <Grid layout={layout} editing={!!draft} onLayout={onLayout}>
            {panelsShown}
          </Grid>
        )}
      </div>

      {editing && catalog && (
        <PanelEditor
          panel={editing.panel}
          catalog={catalog}
          ctx={ctx}
          onCancel={() => setEditing(null)}
          onApply={(panel) => {
            setPanels((panels) =>
              editing.isNew
                ? [...panels, panel]
                : panels.map((p) => (p.id === panel.id ? panel : p)),
            );
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}
