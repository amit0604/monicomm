import { useEffect, useId, useRef, useState } from "react";
import { Bell } from "lucide-react";
import { toast } from "sonner";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { usePolled } from "../../lib/usePolled";
import { Button, StatusPill } from "../ui";

// Mirrors Alert in api/app/modules/dashboard/models.py (only what the bell shows).
interface Alert {
  id: string;
  severity: "info" | "warning" | "critical";
  code: string;
  device_id: string;
  device_name: string | null;
  opened_at: string;
  object?: string | null; // provider_problem: the service, e.g. "Interface Gi1/0/2"
}
interface Summary {
  open_alerts: Alert[];
}

const SEEN_KEY = "monicomm.alerts.seen";
const isSummary = (body: unknown) =>
  typeof body === "object" && body !== null && Array.isArray((body as Summary).open_alerts);

function loadSeen(): Set<string> {
  try {
    const raw = localStorage.getItem(SEEN_KEY);
    const ids: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(ids) ? ids.filter((x) => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

function saveSeen(ids: Set<string>) {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify([...ids]));
  } catch {
    // Private window or blocked storage: the badge just comes back after a reload.
  }
}

function goTo(hash: string) {
  // Same address again (already on that device): nothing would fire, so say it changed.
  if (window.location.hash === `#${hash}`) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else window.location.hash = hash;
}

/** Opens a device on the Dashboard (DashboardPage reads #/dashboard/device/<id>). */
const deviceHash = (id: string) => `/dashboard/device/${encodeURIComponent(id)}`;

/**
 * The top bar's bell: the Dashboard's open alerts, refreshed every 30 seconds. The badge counts
 * alerts not yet seen in this browser; a new critical alert also shows a toast.
 */
export function Notifications() {
  const { t, relative, absolute } = useI18n();
  const { data, error } = usePolled<Summary>("/api/v1/dashboard/summary", isSummary);
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(loadSeen);
  const known = useRef<Set<string> | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();

  const alerts = data?.open_alerts ?? [];
  const unseen = alerts.filter((a) => !seen.has(a.id)).length;
  const text = (a: Alert) =>
    t(`dash.a_${a.code}` as MessageKey) + (a.object ? `: ${a.object}` : "");

  // Toast for critical alerts that appear while the app is open (not for those already open).
  useEffect(() => {
    if (!data) return;
    const ids = new Set(data.open_alerts.map((a) => a.id));
    if (known.current) {
      for (const a of data.open_alerts) {
        if (a.severity === "critical" && !known.current.has(a.id) && !seen.has(a.id)) {
          toast.error(text(a), {
            description: a.device_name ?? a.device_id,
            action: { label: t("notify.open"), onClick: () => goTo(deviceHash(a.device_id)) },
          });
        }
      }
    }
    known.current = ids;
    // Only new data should toast; seen and t changing must not repeat it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  // Opening the list marks what it shows as seen. Closed alerts are dropped from the store.
  useEffect(() => {
    if (!open || !data) return;
    const next = new Set(data.open_alerts.map((a) => a.id));
    setSeen(next);
    saveSeen(next);
  }, [open, data]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        root.current?.querySelector<HTMLButtonElement>(".notify__bell")?.focus();
      }
    };
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onDown);
    };
  }, [open]);

  const go = (hash: string) => {
    setOpen(false);
    goTo(hash);
  };
  const label = unseen > 0 ? t("notify.label_new", { n: unseen }) : t("topbar.alerts");

  return (
    <div className="notify" ref={root}>
      <Button
        variant="ghost"
        iconOnly
        className="notify__bell"
        aria-label={label}
        title={label}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
      >
        <Bell size={16} aria-hidden="true" />
        {unseen > 0 && (
          <span className="notify__badge" aria-hidden="true">
            {unseen > 99 ? "99+" : unseen}
          </span>
        )}
      </Button>
      {open && (
        <section id={panelId} className="notify__panel" aria-label={t("topbar.alerts")}>
          <header className="notify__head">
            <h2 className="notify__title">{t("notify.title")}</h2>
            <span className="muted">{t("notify.count", { n: alerts.length })}</span>
          </header>
          {data === null && error !== null && (
            <p className="notify__empty" role="status">
              {t("notify.error")}
            </p>
          )}
          {data === null && error === null && (
            <p className="notify__empty" role="status">
              {t("notify.loading")}
            </p>
          )}
          {data !== null && alerts.length === 0 && (
            <p className="notify__empty">{t("dash.no_alerts")}</p>
          )}
          {alerts.length > 0 && (
            <ul className="notify__list">
              {alerts.map((a) => (
                <li key={a.id}>
                  <button
                    type="button"
                    className="notify__item"
                    onClick={() => go(deviceHash(a.device_id))}
                  >
                    <StatusPill status={a.severity} label={t(`dash.g_${a.severity}`)} />
                    <span className="notify__text">
                      {text(a)}
                      <bdi className="muted">{a.device_name ?? a.device_id}</bdi>
                    </span>
                    <span className="muted notify__time" title={absolute(a.opened_at)}>
                      {relative(a.opened_at)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <footer className="notify__foot">
            <button type="button" className="notify__link" onClick={() => go("/dashboard")}>
              {t("notify.view_dashboard")}
            </button>
          </footer>
        </section>
      )}
    </div>
  );
}
