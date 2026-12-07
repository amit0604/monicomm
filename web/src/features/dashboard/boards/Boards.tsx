import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Copy, LayoutDashboard, Plus, Search, Star } from "lucide-react";
import { ApiError } from "../../../lib/api";
import {
  Button,
  EmptyState,
  ErrorState,
  Panel,
  Skeleton,
  StatusPill,
} from "../../../components/ui";
import { useText } from "../text";
import { boardsApi, emptySpec, type BoardList, type BoardSummary } from "./api";
import { Board } from "./Board";
import "./boards.css";

type Show = "all" | "starred" | "mine";
const HASH = /^#\/?dashboard\/boards(?:\/([0-9a-f-]{36}))?$/;

/** #/dashboard/boards/<id> opens a dashboard, so a link to it can be shared. */
export function boardFromHash(): string | null {
  return HASH.exec(window.location.hash)?.[1] ?? null;
}

function setHash(id: string | null) {
  const next = id ? `#/dashboard/boards/${id}` : "#/dashboard/boards";
  if (window.location.hash !== next) history.replaceState(null, "", next);
}

export default function Boards({ onDevice }: { onDevice: (id: string) => void }) {
  const { t, relative } = useText();
  const [open, setOpen] = useState<string | null>(boardFromHash);
  const [list, setList] = useState<BoardList | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [me, setMe] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    boardsApi
      .list()
      .then(setList, (err: unknown) => setError(err instanceof ApiError ? err.status : 0));
  }, []);
  useEffect(() => {
    if (!open) load();
  }, [open, load]);
  useEffect(() => setHash(open), [open]);
  useEffect(() => {
    const onHash = () => {
      if (HASH.test(window.location.hash)) setOpen(boardFromHash());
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
      .filter((b) => show !== "starred" || b.starred)
      .filter((b) => show !== "mine" || b.owner === me)
      .filter((b) => !q || `${b.title} ${b.description} ${b.owner}`.toLowerCase().includes(q))
      .sort((a, b) => Number(b.starred) - Number(a.starred) || a.title.localeCompare(b.title));
  }, [list, search, show, me]);

  const create = async (from?: BoardSummary) => {
    try {
      const source = from ? await boardsApi.get(from.id) : null;
      const created = await boardsApi.create({
        title: source ? `${source.title} ${t("b_copy_suffix")}` : t("b_new_title"),
        description: source?.description ?? "",
        sharing: "private",
        spec: source?.spec ?? emptySpec(),
      });
      setOpen(created.id);
    } catch {
      toast.error(t("b_save_failed"));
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

  if (open) {
    return (
      <Board
        key={open}
        id={open}
        canCreate={list?.can_create ?? true}
        onBack={() => setOpen(null)}
        onOpen={setOpen}
        onDevice={onDevice}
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
          {(["all", "starred", "mine"] as const).map((s) => (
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
        {list.can_create && (
          <Button variant="primary" className="push" onClick={() => void create()}>
            <Plus size={16} aria-hidden="true" />
            {t("b_new")}
          </Button>
        )}
      </div>
      {items.length === 0 ? (
        <EmptyState
          icon={<LayoutDashboard size={28} />}
          title={list.items.length ? t("b_none_match") : t("b_none")}
          body={
            list.items.length ? undefined : list.can_create ? t("b_none_body") : t("b_none_viewer")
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
                        {b.description && (
                          <div className="muted board-list__desc">{b.description}</div>
                        )}
                      </td>
                      <td>
                        <bdi>{b.owner}</bdi>
                      </td>
                      <td>
                        <StatusPill
                          status={b.sharing === "everyone" ? "info" : "neutral"}
                          label={t(
                            b.sharing === "everyone" ? "b_sharing_everyone" : "b_sharing_private",
                          )}
                        />
                      </td>
                      <td className="nowrap">{relative(b.updated_at)}</td>
                      <td>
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
