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
  ArrowLeft,
  Copy,
  Pencil,
  Plus,
  RotateCw,
  Save,
  Share2,
  Star,
  Trash2,
  X,
} from "lucide-react";
import { ApiError } from "../../../lib/api";
import { Button, EmptyState, ErrorState, Skeleton } from "../../../components/ui";
import { useText } from "../text";
import {
  boardsApi,
  REFRESH_S,
  TIME_RANGES,
  type Board as BoardData,
  type Catalog,
  type Panel,
  type RefreshS,
  type Spec,
  type TimeRange,
} from "./api";
import { PanelEditor, retype } from "./Editor";
import { PanelFrame, useDevices, type BoardContext } from "./Panels";
import { sharingKey } from "./format";
import { ShareDialog } from "./Share";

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
}) {
  const { t, relative } = useText();
  const [board, setBoard] = useState<BoardData | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState<{ panel: Panel; isNew: boolean } | null>(null);
  const [range, setRange] = useState<TimeRange>("24h");
  const [refresh, setRefresh] = useState<RefreshS>(0);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [sharing, setSharing] = useState(false);
  const devices = useDevices();

  const load = useCallback(() => {
    setError(null);
    boardsApi
      .get(props.id)
      .then((b) => {
        setBoard(b);
        setRange(b.spec.time);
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
  const ctx: BoardContext = useMemo(
    () => ({ range, tick, devices, onDevice: props.onDevice }),
    [range, tick, devices, props.onDevice],
  );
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
              {board.can_share && (
                <Button
                  variant="danger"
                  iconOnly
                  aria-label={t("b_delete")}
                  title={t("b_delete")}
                  onClick={() => void remove()}
                >
                  <Trash2 size={16} aria-hidden="true" />
                </Button>
              )}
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
          <p className="muted board__hint">{t("b_edit_hint")}</p>
        </div>
      ) : (
        <p className="muted board__meta">
          {board.description && <span>{board.description} · </span>}
          {t("b_owner")} <bdi>{board.owner}</bdi> · {t(sharingKey(board))} · {t("b_updated")}{" "}
          {relative(board.updated_at)}
        </p>
      )}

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
            {spec.panels.map((panel) => (
              <div key={panel.id}>
                <PanelFrame panel={panel} ctx={ctx} actions={actionsFor(panel)} editing={!!draft} />
              </div>
            ))}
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
