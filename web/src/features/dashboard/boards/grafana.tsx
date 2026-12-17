import { useEffect, useRef, useState } from "react";
import { BarChart3, Download, ExternalLink, Search } from "lucide-react";
import { ApiError } from "../../../lib/api";
import { Button, EmptyState, ErrorState, Skeleton, StatusPill } from "../../../components/ui";
import { useText } from "../text";
import {
  grafanaApi,
  type GrafanaDashboard,
  type GrafanaImport,
  type GrafanaImportInput,
  type GrafanaPanelRef,
  type GrafanaSource,
  type GrafanaStatus,
  type Panel,
  type TimeRange,
} from "./api";
import { useThemeKey } from "./theme";

// Grafana dashboards imported into Monicomm (PROJECT.md 2.2). The server turns what it can into
// native panels; the rest are "grafana" panels, shown here from the site's Grafana through its
// panel embed. That needs the Grafana address reachable from this browser, `allow_embedding`
// in grafana.ini, and the address allowed in MONICOMM_GRAFANA_FRAME_SRC (docs/admin-guide.md).

let status: Promise<GrafanaStatus> | null = null;

/** The Grafana connection as the browser needs it; asked once per page load. */
export function useGrafanaStatus(): GrafanaStatus | null {
  const [value, setValue] = useState<GrafanaStatus | null>(null);
  useEffect(() => {
    status ??= grafanaApi.status().catch(() => ({ connected: false, embed_url: null }));
    let live = true;
    void status.then((s) => live && setValue(s));
    return () => {
      live = false;
    };
  }, []);
  return value;
}

/** Forget the cached status (after an admin changed the connection, and in tests). */
export function resetGrafanaStatus() {
  status = null;
}

/** The address of one Grafana panel's embed (/d-solo/...), for the dashboard's time range. */
export function embedSrc(base: string, ref: GrafanaPanelRef, range: TimeRange, dark: boolean) {
  const params = new URLSearchParams({
    orgId: String(ref.org_id),
    panelId: String(ref.panel_id),
    from: `now-${range}`,
    to: "now",
    theme: dark ? "dark" : "light",
    hideLogo: "true", // the "Powered by Grafana" badge covers small panels
    kiosk: "true", // no Grafana menus, should Grafana show more than the panel
  });
  const path = `/d-solo/${encodeURIComponent(ref.uid)}/${encodeURIComponent(ref.slug || "_")}`;
  return `${base.replace(/\/+$/, "")}${path}?${params.toString()}`;
}

/** The panel in Grafana itself, for when it can't be shown here. */
export function grafanaPanelUrl(base: string, ref: GrafanaPanelRef, range: TimeRange) {
  const params = new URLSearchParams({
    orgId: String(ref.org_id),
    viewPanel: String(ref.panel_id),
    from: `now-${range}`,
    to: "now",
  });
  const path = `/d/${encodeURIComponent(ref.uid)}/${encodeURIComponent(ref.slug || "_")}`;
  return `${base.replace(/\/+$/, "")}${path}?${params.toString()}`;
}

/** A panel shown from Grafana: an iframe, or why it can't be shown. */
export function GrafanaBody(props: { panel: Panel; range: TimeRange; tick: number }) {
  const { t } = useText();
  const grafana = useGrafanaStatus();
  const dark = useThemeKey() === "dark";
  const ref = props.panel.options.grafana;
  if (!grafana) return <Skeleton rows={2} label={t("b_loading")} />;
  if (!ref || !grafana.embed_url) {
    const blocked = grafana.embed_blocked;
    const body = !grafana.connected
      ? t("b_grafana_not_set_up")
      : blocked
        ? t(`b_grafana_blocked_${blocked}`).replaceAll("{origin}", grafana.origin ?? "")
        : t("b_grafana_embed_off");
    return (
      <div className="board-grafana-off">
        <EmptyState icon={<BarChart3 size={24} />} title={t("b_grafana_not_shown")} body={body} />
        {ref && grafana.grafana_url && (
          <a
            className="board-grafana-off__link"
            href={grafanaPanelUrl(grafana.grafana_url, ref, props.range)}
            target="_blank"
            rel="noreferrer noopener"
          >
            <ExternalLink size={14} aria-hidden="true" />
            {t("b_grafana_open")}
          </a>
        )}
      </div>
    );
  }
  return (
    <iframe
      key={props.tick} // the dashboard's refresh reloads it
      className="board-grafana"
      title={props.panel.title || t("b_untitled_panel")}
      src={embedSrc(grafana.embed_url, ref, props.range, dark)}
      loading="lazy"
      referrerPolicy="no-referrer"
      sandbox="allow-scripts allow-same-origin allow-popups"
    />
  );
}

const REASONS = new Set(["no_uid", "no_panel_id", "too_many", "invalid"]);

/** Under an imported dashboard's title: where it came from and what was left out. */
export function GrafanaImportInfo({ source }: { source: GrafanaSource }) {
  const { t, relative } = useText();
  return (
    <details className="board-grafana-info glass">
      <summary>
        {t("b_grafana_from")
          .replace("{title}", source.title || source.uid || "Grafana")
          .replace("{when}", relative(source.imported_at))}{" "}
        <StatusPill status="info" label={`${source.native} ${t("b_grafana_native")}`} />{" "}
        <StatusPill status="neutral" label={`${source.embedded} ${t("b_grafana_embedded")}`} />{" "}
        {source.skipped.length > 0 && (
          <StatusPill
            status="warning"
            label={`${source.skipped.length} ${t("b_grafana_skipped")}`}
          />
        )}
      </summary>
      {source.skipped.length > 0 ? (
        <ul className="board-grafana-info__list">
          {source.skipped.map((s, i) => (
            <li key={i}>
              <bdi>{s.title || s.type || t("b_untitled_panel")}</bdi>
              {": "}
              <span className="muted">
                {t(
                  REASONS.has(s.reason)
                    ? (`b_grafana_reason_${s.reason}` as "b_grafana_reason_invalid")
                    : "b_grafana_reason_invalid",
                )}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">{t("b_grafana_all_imported")}</p>
      )}
    </details>
  );
}

/** "Imported: 8 drawn by Monicomm, 3 shown from Grafana, 1 not imported." */
export function importSummary(r: GrafanaImport, t: ReturnType<typeof useText>["t"]): string {
  return t(r.updated ? "b_grafana_updated" : "b_grafana_imported")
    .replace("{native}", String(r.native))
    .replace("{embedded}", String(r.embedded))
    .replace("{skipped}", String(r.skipped.length));
}

export type Ask = (message: string) => boolean;

/**
 * Import one Grafana dashboard. When one was imported from it before, ask whether to update that
 * one (when this user may) or to add another.
 */
export async function importGrafana(
  body: GrafanaImportInput,
  t: ReturnType<typeof useText>["t"],
  ask: Ask = (m) => window.confirm(m),
): Promise<GrafanaImport | null> {
  try {
    return await grafanaApi.import(body);
  } catch (err) {
    const info = err instanceof ApiError && err.status === 409 ? err.info : undefined;
    if (info?.code !== "already_imported") throw err;
    const title = String(info.title ?? "");
    if (info.can_edit && ask(t("b_grafana_ask_update").replace("{title}", title)))
      return grafanaApi.import({ ...body, replace: String(info.id) });
    if (ask(t("b_grafana_ask_new").replace("{title}", title)))
      return grafanaApi.import({ ...body, new: true });
    return null;
  }
}

/** "From Grafana": search the connected Grafana and import the dashboards ticked. */
export function GrafanaPicker(props: {
  onClose: () => void;
  onImported: (results: GrafanaImport[], failed: number) => void;
}) {
  const { t } = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<GrafanaDashboard[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    dialog.current?.showModal?.();
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => {
      setError(null);
      grafanaApi.search(query.trim()).then(
        (r) => setItems(r.items),
        (err: unknown) => setError(err instanceof ApiError ? (err.detail ?? "failed") : "failed"),
      );
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  const toggle = (uid: string, on: boolean) =>
    setPicked((p) => {
      const next = new Set(p);
      if (on) next.add(uid);
      else next.delete(uid);
      return next;
    });

  const run = async () => {
    setBusy(true);
    const results: GrafanaImport[] = [];
    let failed = 0;
    for (const item of items ?? []) {
      if (!picked.has(item.uid)) continue;
      // imported before: update that one (the server refuses when this user can't edit it)
      const earlier = item.imported[0];
      try {
        results.push(
          await grafanaApi.import(
            earlier ? { uid: item.uid, replace: earlier.id } : { uid: item.uid },
          ),
        );
      } catch {
        failed += 1;
      }
    }
    setBusy(false);
    props.onImported(results, failed);
  };

  const errorText = (code: string) =>
    t(
      [
        "unauthorized",
        "unreachable",
        "not_configured",
        "dns",
        "refused",
        "timeout",
        "tls_untrusted",
        "tls_name",
        "tls_not_https",
        "tls",
        "redirected",
      ].includes(code)
        ? (`b_grafana_error_${code}` as "b_grafana_error_unreachable")
        : "b_grafana_error_failed",
    );

  return (
    <dialog
      ref={dialog}
      className="board-share glass"
      aria-labelledby="board-grafana-title"
      onCancel={(e) => {
        e.preventDefault();
        props.onClose();
      }}
    >
      <div className="board-editor__form">
        <header className="board-editor__head">
          <h2 id="board-grafana-title" className="panel__title">
            {t("b_grafana_pick")}
          </h2>
        </header>
        <div className="board-editor__scroll">
          <div className="search">
            <Search size={16} aria-hidden="true" />
            <input
              className="dash-field"
              type="search"
              placeholder={t("b_grafana_search")}
              aria-label={t("b_grafana_search")}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          {error ? (
            <ErrorState message={errorText(error)} />
          ) : !items ? (
            <Skeleton rows={3} label={t("b_loading")} />
          ) : items.length === 0 ? (
            <EmptyState title={t("b_grafana_none")} />
          ) : (
            <ul className="board-grafana-list">
              {items.map((item) => (
                <li key={item.uid}>
                  <label className="board-check">
                    <input
                      type="checkbox"
                      checked={picked.has(item.uid)}
                      onChange={(e) => toggle(item.uid, e.target.checked)}
                    />
                    <span>
                      <bdi>{item.title}</bdi>
                      {item.folder && (
                        <span className="muted">
                          {" · "}
                          <bdi>{item.folder}</bdi>
                        </span>
                      )}
                    </span>
                  </label>
                  {item.imported.length > 0 && (
                    <StatusPill status="info" label={t("b_grafana_already")} />
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
        <footer className="board-editor__foot">
          <Button onClick={props.onClose}>{t("b_cancel")}</Button>
          <Button variant="primary" disabled={busy || picked.size === 0} onClick={() => void run()}>
            <Download size={16} aria-hidden="true" />
            {t("b_grafana_import_n").replace("{n}", String(picked.size))}
          </Button>
        </footer>
      </div>
    </dialog>
  );
}
