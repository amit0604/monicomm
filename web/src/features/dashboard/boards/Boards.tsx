import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import { toast } from "sonner";
import {
  Archive,
  ArchiveRestore,
  BarChart3,
  Copy,
  LayoutDashboard,
  Plus,
  Search,
  Star,
  Trash2,
  Tv,
  Upload,
} from "lucide-react";
import { ApiError } from "../../../lib/api";
import {
  Button,
  EmptyState,
  ErrorState,
  Panel,
  Skeleton,
  StatusPill,
  Tag,
} from "../../../components/ui";
import { useText } from "../text";
import { boardsApi, type BoardInput, type BoardList, type BoardSummary } from "./api";
import { Board } from "./Board";
import { sharingKey } from "./format";
import { useDevices } from "./Panels";
import { templateSpec, TEMPLATES, type TemplateId } from "./templates";
import { fromExport, ImportError, MAX_IMPORT_BYTES } from "./transfer";
import { GrafanaPicker, importGrafana, importSummary, useGrafanaStatus, type Ask } from "./grafana";
import type { GrafanaImport } from "./api";

/** Grafana's dashboard JSON can be much bigger than a Monicomm export (api: grafana.MAX_BYTES). */
const MAX_GRAFANA_BYTES = 10 * 1024 * 1024;

/** A Grafana dashboard JSON (the model, the HTTP API's reply or an external export)? */
export function isGrafana(raw: unknown): raw is Record<string, unknown> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
  const o = raw as Record<string, unknown>;
  if (o.kind === "monicomm-dashboard") return false;
  const model = (o.dashboard && typeof o.dashboard === "object" ? o.dashboard : o) as Record<
    string,
    unknown
  >;
  return Array.isArray(model.panels) || Array.isArray(model.rows);
}
import "./boards.css";

/** Archived dashboards show only under "archived"; the other views hide them. */
type Show = "all" | "starred" | "mine" | "archived";
const HASH = /^#\/?dashboard\/boards(?:\/([0-9a-f-]{36}))?(?:\?([^#]*))?$/;
const UUID = /^[0-9a-f-]{36}$/;

/** #/dashboard/boards/<id> opens a dashboard, so a link to it can be shared. */
export function boardFromHash(): string | null {
  return HASH.exec(window.location.hash)?.[1] ?? null;
}

/** A wall screen: ?kiosk=1, optionally rotating through other dashboards (?rotate=<id>,<id>&every=60). */
interface Kiosk {
  rotate: string[];
  every: number; // seconds per dashboard
}

function kioskFromHash(): Kiosk | null {
  const params = new URLSearchParams(HASH.exec(window.location.hash)?.[2] ?? "");
  if (params.get("kiosk") !== "1") return null;
  const rotate = (params.get("rotate") ?? "").split(",").filter((id) => UUID.test(id));
  const every = Number(params.get("every"));
  return { rotate: rotate.slice(0, 20), every: every >= 10 && every <= 3600 ? every : 60 };
}

function setHash(id: string | null, kiosk: Kiosk | null) {
  let next = id ? `#/dashboard/boards/${id}` : "#/dashboard/boards";
  if (id && kiosk) {
    next += "?kiosk=1";
    if (kiosk.rotate.length > 1) next += `&rotate=${kiosk.rotate.join(",")}&every=${kiosk.every}`;
  }
  const now = window.location.hash;
  // keep a link's variable choices (…?device=demo-1) while that dashboard stays open
  if (id && !kiosk && now.startsWith(`${next}?`) && !now.includes("kiosk=1")) return;
  if (now !== next) history.replaceState(null, "", next);
}

function fullScreen(on: boolean) {
  try {
    if (on && !document.fullscreenElement) void document.documentElement.requestFullscreen?.();
    if (!on && document.fullscreenElement) void document.exitFullscreen?.();
  } catch {
    // not allowed here: the kiosk view still fills the window
  }
}

/** "New dashboard": a blank one or a starter template. */
function TemplatePicker(props: { onPick: (id: TemplateId) => void; onClose: () => void }) {
  const { t } = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal?.();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="board-share glass"
      aria-labelledby="board-tpl-title"
      onCancel={(e) => {
        e.preventDefault();
        props.onClose();
      }}
    >
      <div className="board-editor__form">
        <header className="board-editor__head">
          <h2 id="board-tpl-title" className="panel__title">
            {t("b_new")}
          </h2>
        </header>
        <div className="board-editor__scroll">
          <ul className="board-templates">
            {TEMPLATES.map((id) => (
              <li key={id}>
                <button type="button" className="board-template" onClick={() => props.onPick(id)}>
                  <span className="board-template__name">{t(`b_tpl_${id}`)}</span>
                  <span className="muted">{t(`b_tpl_${id}_body`)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
        <footer className="board-editor__foot">
          <Button onClick={props.onClose}>{t("b_cancel")}</Button>
        </footer>
      </div>
    </dialog>
  );
}

export default function Boards({
  onDevice,
  ask = (m) => window.confirm(m),
}: {
  onDevice: (id: string) => void;
  /** Asks a yes / no question (tests answer it). */
  ask?: Ask;
}) {
  const { t, relative } = useText();
  const [open, setOpen] = useState<string | null>(boardFromHash);
  const [list, setList] = useState<BoardList | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [me, setMe] = useState<string | null>(null);
  const [kiosk, setKiosk] = useState<Kiosk | null>(kioskFromHash);
  const [picking, setPicking] = useState(false);
  const [pickingGrafana, setPickingGrafana] = useState(false);
  const grafana = useGrafanaStatus();
  const fileInput = useRef<HTMLInputElement>(null);
  const devices = useDevices();

  const load = useCallback(() => {
    setError(null);
    boardsApi
      .list()
      .then(setList, (err: unknown) => setError(err instanceof ApiError ? err.status : 0));
  }, []);
  useEffect(() => {
    if (!open) load();
  }, [open, load]);
  useEffect(() => setHash(open, kiosk), [open, kiosk]);
  useEffect(() => {
    const onHash = () => {
      if (!HASH.test(window.location.hash)) return;
      setOpen(boardFromHash());
      setKiosk(kioskFromHash());
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    fetch("/api/v1/auth/me")
      .then((r) => (r.ok ? r.json() : null))
      .then((u: { name?: string } | null) => setMe(u?.name ?? "local"))
      .catch(() => setMe("local"));
  }, []);

  const items = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (list?.items ?? [])
      .filter((b) => (show === "archived") === Boolean(b.archived))
      .filter((b) => show !== "starred" || b.starred)
      .filter((b) => show !== "mine" || b.owner === me)
      .filter((b) => !q || `${b.title} ${b.description} ${b.owner}`.toLowerCase().includes(q))
      .sort((a, b) => Number(b.starred) - Number(a.starred) || a.title.localeCompare(b.title));
  }, [list, search, show, me]);

  // the wall screen moves on to the next dashboard of its list
  useEffect(() => {
    if (!kiosk || kiosk.rotate.length < 2) return;
    const timer = setInterval(() => {
      setOpen((now) => kiosk.rotate[(kiosk.rotate.indexOf(now ?? "") + 1) % kiosk.rotate.length]);
    }, kiosk.every * 1000);
    return () => clearInterval(timer);
  }, [kiosk]);

  const startKiosk = (ids: string[]) => {
    if (!ids.length) return;
    fullScreen(true);
    setKiosk({ rotate: ids.length > 1 ? ids : [], every: 60 });
    setOpen(ids[0]);
  };
  const stopKiosk = () => {
    fullScreen(false);
    setKiosk(null);
  };

  const make = async (input: BoardInput, done?: () => void) => {
    try {
      const created = await boardsApi.create(input);
      done?.();
      setOpen(created.id);
    } catch (err) {
      toast.error(
        err instanceof ApiError && err.status === 422 ? t("b_import_invalid") : t("b_save_failed"),
      );
    }
  };

  const create = async (from: BoardSummary) => {
    try {
      const source = await boardsApi.get(from.id);
      await make({
        title: `${source.title} ${t("b_copy_suffix")}`,
        description: source.description,
        sharing: "private",
        spec: source.spec,
      });
    } catch {
      toast.error(t("b_save_failed"));
    }
  };

  const fromTemplate = (id: TemplateId) => {
    setPicking(false);
    void make({
      title: id === "blank" ? t("b_new_title") : t(`b_tpl_${id}`),
      description: id === "blank" ? "" : t(`b_tpl_${id}_body`),
      sharing: "private",
      spec: templateSpec(id, (key) => t(key as Parameters<typeof t>[0])),
    });
  };

  /** Tell how a Grafana import went, then open the dashboard. */
  const grafanaDone = (result: GrafanaImport) => {
    const summary = importSummary(result, t);
    if (result.missing_devices.length)
      toast.warning(
        `${summary} ${t("b_grafana_missing").replace("{devices}", result.missing_devices.join(", "))}`,
      );
    else toast.success(summary);
    setOpen(result.dashboard.id);
  };

  const importGrafanaFile = async (raw: Record<string, unknown>) => {
    try {
      const result = await importGrafana({ dashboard: raw }, t, ask);
      if (result) grafanaDone(result);
    } catch (err) {
      const code = err instanceof ApiError ? err.detail : undefined;
      toast.error(code === "old_format" ? t("b_grafana_old_format") : t("b_grafana_bad"));
    }
  };

  const importFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // the same file can be chosen again
    if (!file) return;
    if (file.size > MAX_GRAFANA_BYTES) {
      toast.error(t("b_import_too_big"));
      return;
    }
    const text = await file.text();
    let raw: unknown = null;
    try {
      raw = JSON.parse(text);
    } catch {
      // not JSON: fromExport says so below
    }
    if (isGrafana(raw)) {
      await importGrafanaFile(raw);
      return;
    }
    if (file.size > MAX_IMPORT_BYTES) {
      toast.error(t("b_import_too_big"));
      return;
    }
    try {
      const { input, missing } = fromExport(text, devices, t("b_import_missing_tag"));
      await make(input, () =>
        missing.length
          ? toast.warning(t("b_import_missing").replace("{devices}", missing.join(", ")))
          : toast.success(t("b_imported")),
      );
    } catch (err) {
      toast.error(err instanceof ImportError ? t("b_import_bad") : t("b_save_failed"));
    }
  };

  const archive = async (b: BoardSummary) => {
    const on = !b.archived;
    try {
      await boardsApi.archive(b.id, on);
      setList(
        (l) =>
          l && { ...l, items: l.items.map((i) => (i.id === b.id ? { ...i, archived: on } : i)) },
      );
      toast.success(t(on ? "b_archived_toast" : "b_unarchived_toast"));
    } catch {
      toast.error(t("b_save_failed"));
    }
  };

  const remove = async (b: BoardSummary) => {
    const shared = b.shared || b.sharing === "everyone";
    const ask = t(shared ? "b_confirm_delete_shared" : "b_confirm_delete");
    if (!window.confirm(ask.replace("{title}", b.title))) return;
    try {
      await boardsApi.remove(b.id);
      setList((l) => l && { ...l, items: l.items.filter((i) => i.id !== b.id) });
      toast.success(t("b_deleted"));
    } catch {
      toast.error(t("b_delete_failed"));
    }
  };

  const star = async (b: BoardSummary) => {
    try {
      await boardsApi.star(b.id, !b.starred);
      setList(
        (l) =>
          l && {
            ...l,
            items: l.items.map((i) => (i.id === b.id ? { ...i, starred: !b.starred } : i)),
          },
      );
    } catch {
      toast.error(t("b_save_failed"));
    }
  };

  const starred = (list?.items ?? []).filter((b) => b.starred && !b.archived);

  if (open) {
    return (
      <Board
        key={open}
        id={open}
        canCreate={list?.can_create ?? true}
        onBack={() => setOpen(null)}
        onOpen={setOpen}
        onDevice={onDevice}
        kiosk={kiosk !== null}
        onKiosk={() => startKiosk([open])}
        onExitKiosk={stopKiosk}
      />
    );
  }

  if (error !== null) {
    const message = error === 503 ? t("b_db_unavailable") : t("b_load_failed");
    return <ErrorState message={message} onRetry={load} retryLabel={t("b_retry")} />;
  }
  if (!list) return <Skeleton rows={4} label={t("b_loading")} />;

  return (
    <>
      <div className="dash__bar">
        <div className="search">
          <Search size={16} aria-hidden="true" />
          <input
            className="dash-field"
            type="search"
            placeholder={t("b_search")}
            aria-label={t("b_search")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <nav className="tabs" aria-label={t("b_show")}>
          {(["all", "starred", "mine", "archived"] as const).map((s) => (
            <button
              key={s}
              type="button"
              className="tabs__item"
              aria-current={show === s ? "page" : undefined}
              onClick={() => setShow(s)}
            >
              {t(`b_show_${s}`)}
            </button>
          ))}
        </nav>
        <span className="push board__controls">
          {starred.length > 0 && (
            <Button onClick={() => startKiosk(starred.map((b) => b.id))}>
              <Tv size={16} aria-hidden="true" />
              {t("b_kiosk_starred")}
            </Button>
          )}
          {list.can_create && (
            <>
              <input
                ref={fileInput}
                type="file"
                accept="application/json,.json"
                className="visually-hidden"
                tabIndex={-1}
                aria-hidden="true"
                onChange={(e) => void importFile(e)}
              />
              <Button onClick={() => fileInput.current?.click()} title={t("b_import_hint")}>
                <Upload size={16} aria-hidden="true" />
                {t("b_import")}
              </Button>
              {grafana?.connected && (
                <Button onClick={() => setPickingGrafana(true)}>
                  <BarChart3 size={16} aria-hidden="true" />
                  {t("b_grafana_from_button")}
                </Button>
              )}
              <Button variant="primary" onClick={() => setPicking(true)}>
                <Plus size={16} aria-hidden="true" />
                {t("b_new")}
              </Button>
            </>
          )}
        </span>
      </div>
      {picking && <TemplatePicker onPick={fromTemplate} onClose={() => setPicking(false)} />}
      {pickingGrafana && (
        <GrafanaPicker
          onClose={() => setPickingGrafana(false)}
          onImported={(results, failed) => {
            setPickingGrafana(false);
            if (failed) toast.error(t("b_grafana_some_failed").replace("{n}", String(failed)));
            if (results.length === 1) grafanaDone(results[0]);
            else if (results.length) {
              toast.success(t("b_grafana_imported_n").replace("{n}", String(results.length)));
              load();
            }
          }}
        />
      )}
      {items.length === 0 ? (
        <EmptyState
          icon={<LayoutDashboard size={28} />}
          title={
            show === "archived" && !search.trim()
              ? t("b_none_archived")
              : list.items.length
                ? t("b_none_match")
                : t("b_none")
          }
          body={
            show === "archived"
              ? t("b_none_archived_body")
              : list.items.length
                ? undefined
                : list.can_create
                  ? t("b_none_body")
                  : t("b_none_viewer")
          }
        />
      ) : (
        <Panel flush title={t("b_dashboards")}>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>
                    <span className="visually-hidden">{t("b_star")}</span>
                  </th>
                  <th>{t("b_title")}</th>
                  <th>{t("b_owner")}</th>
                  <th>{t("b_sharing")}</th>
                  <th>{t("b_updated")}</th>
                  <th>
                    <span className="visually-hidden">{t("b_actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((b) => {
                  const starLabel = `${b.starred ? t("b_unstar") : t("b_star")}: ${b.title}`;
                  const archiveLabel = `${b.archived ? t("b_unarchive") : t("b_archive")}: ${b.title}`;
                  return (
                    <tr key={b.id}>
                      <td>
                        <Button
                          iconOnly
                          size="sm"
                          variant="ghost"
                          aria-label={starLabel}
                          title={starLabel}
                          aria-pressed={b.starred}
                          onClick={() => void star(b)}
                        >
                          <Star
                            size={16}
                            aria-hidden="true"
                            className={b.starred ? "board-star--on" : undefined}
                          />
                        </Button>
                      </td>
                      <td>
                        <button type="button" className="link" onClick={() => setOpen(b.id)}>
                          {b.title}
                        </button>
                        {b.grafana_uid && <Tag muted>{t("b_grafana_tag")}</Tag>}
                        {b.description && (
                          <div className="muted board-list__desc">{b.description}</div>
                        )}
                      </td>
                      <td>
                        <bdi>{b.owner}</bdi>
                      </td>
                      <td>
                        <StatusPill
                          status={b.sharing === "everyone" || b.shared ? "info" : "neutral"}
                          label={t(sharingKey(b))}
                        />
                      </td>
                      <td className="nowrap">{relative(b.updated_at)}</td>
                      <td className="nowrap">
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={archiveLabel}
                          title={archiveLabel}
                          onClick={() => void archive(b)}
                        >
                          {b.archived ? (
                            <ArchiveRestore size={14} aria-hidden="true" />
                          ) : (
                            <Archive size={14} aria-hidden="true" />
                          )}
                        </Button>
                        {b.archived && b.can_share && (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`${t("b_delete")}: ${b.title}`}
                            title={t("b_delete")}
                            onClick={() => void remove(b)}
                          >
                            <Trash2 size={14} aria-hidden="true" />
                          </Button>
                        )}
                        {list.can_create && (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`${t("b_duplicate")}: ${b.title}`}
                            title={t("b_duplicate")}
                            onClick={() => void create(b)}
                          >
                            <Copy size={14} aria-hidden="true" />
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </>
  );
}
