import { PlugZap, Save, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button, ErrorState, Panel, Skeleton, StatusPill } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { grafanaApi, type GrafanaForm, type GrafanaTestResult, type GrafanaView } from "./api";
import { errorKey, NoticeLine, useAction, type Notice } from "./useAction";
import "./admin.css";

const EMPTY: GrafanaForm = {
  url: "",
  embed_url: "",
  token: "",
  verify_tls: true,
  embed: true,
  ai: true,
};
const TEST_ERRORS = new Set([
  "external_url",
  "unreachable",
  "dns",
  "refused",
  "timeout",
  "tls_untrusted",
  "tls_name",
  "tls_not_https",
  "tls",
  "redirected",
  "unauthorized",
  "not_found",
  "too_big",
  "bad_reply",
]);

export function testNotice(r: GrafanaTestResult): Notice {
  if (r.ok) {
    const vars = {
      version: r.version || "?",
      dashboards: r.dashboards ?? 0,
      origin: r.origin ?? "",
    };
    if (r.embedding)
      return { ok: false, key: `grafana.test_ok_embed_${r.embedding}` as MessageKey, vars };
    return { ok: true, key: "grafana.test_ok", vars };
  }
  const code = r.error && TEST_ERRORS.has(r.error) ? r.error : "failed";
  return {
    ok: false,
    key: `grafana.error.${code}` as MessageKey,
    vars: { location: r.location ?? "" },
  };
}

/**
 * Admin > Data sources > Grafana: the site's Grafana, so technicians can import its dashboards
 * and Monicomm can show the panels it can't draw itself from Grafana (panel embed).
 */
export function GrafanaSettings() {
  const { t } = useI18n();
  const [view, setView] = useState<GrafanaView | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [form, setForm] = useState<GrafanaForm>(EMPTY);
  const { busy, notice, run } = useAction<"test" | "save" | "remove">();

  const show = useCallback((v: GrafanaView) => {
    setView(v);
    setForm(
      v.configured
        ? {
            url: v.url,
            embed_url: v.embed_url,
            token: "",
            verify_tls: v.verify_tls,
            embed: v.embed,
            ai: v.ai,
          }
        : EMPTY,
    );
  }, []);
  const load = useCallback(() => {
    setLoadError(null);
    grafanaApi.get().then(show, (e: unknown) => setLoadError(errorKey(e)));
  }, [show]);
  useEffect(load, [load]);

  if (loadError)
    return (
      <Panel title={t("grafana.title")}>
        <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />
      </Panel>
    );
  if (!view) return <Skeleton />;

  const body = { ...form, token: form.token || null };
  const save = (e: FormEvent) => {
    e.preventDefault();
    void run("save", async () => {
      show(await grafanaApi.save(body));
      return { ok: true, key: "grafana.saved" };
    });
  };
  const remove = () => {
    if (!window.confirm(t("grafana.confirm_remove"))) return;
    void run("remove", async () => {
      await grafanaApi.remove();
      show({ configured: false, secret_key: view.secret_key });
      return { ok: true, key: "grafana.removed" };
    });
  };

  return (
    <Panel
      title={t("grafana.title")}
      actions={
        view.configured ? (
          <StatusPill
            status={view.has_token ? "ok" : "info"}
            label={t(view.has_token ? "grafana.connected" : "grafana.connected_no_token")}
          />
        ) : (
          <StatusPill status="neutral" label={t("grafana.not_set_up")} />
        )
      }
    >
      <div className="admin">
        <p className="muted">{t("grafana.intro")}</p>
        <form className="admin__grid" onSubmit={save} aria-label={t("grafana.title")}>
          <label className="field admin__wide">
            {t("grafana.url")}
            <input
              className="admin__control"
              dir="ltr"
              required
              maxLength={300}
              placeholder="http://grafana.noc.local:3000"
              value={form.url}
              onChange={(e) => setForm({ ...form, url: e.target.value })}
            />
          </label>
          <label className="field admin__wide">
            {t("grafana.embed_url")}
            <input
              className="admin__control"
              dir="ltr"
              maxLength={300}
              placeholder={form.url || "https://grafana.noc.local"}
              value={form.embed_url}
              onChange={(e) => setForm({ ...form, embed_url: e.target.value })}
            />
            <span className="muted">{t("grafana.embed_url_help")}</span>
          </label>
          <label className="field admin__wide">
            {t("grafana.token")}
            <input
              className="admin__control"
              type="password"
              dir="ltr"
              autoComplete="new-password"
              maxLength={2000}
              disabled={!view.secret_key}
              placeholder={
                !view.secret_key
                  ? t("mcp.no_secret_key")
                  : view.configured && view.has_token
                    ? t("grafana.token_kept")
                    : "glsa_…"
              }
              value={form.token ?? ""}
              onChange={(e) => setForm({ ...form, token: e.target.value })}
            />
            <span className="muted">{t("grafana.token_help")}</span>
          </label>
          <label className="admin__check admin__wide">
            <input
              type="checkbox"
              checked={form.embed}
              onChange={(e) => setForm({ ...form, embed: e.target.checked })}
            />
            {t("grafana.embed")}
          </label>
          <label className="admin__check admin__wide">
            <input
              type="checkbox"
              checked={form.ai}
              onChange={(e) => setForm({ ...form, ai: e.target.checked })}
            />
            <span>
              {t("grafana.ai")}
              <span className="muted"> {t("grafana.ai_help")}</span>
            </span>
          </label>
          <label className="admin__check admin__wide">
            <input
              type="checkbox"
              checked={form.verify_tls}
              onChange={(e) => setForm({ ...form, verify_tls: e.target.checked })}
            />
            {t("grafana.verify_tls")}
          </label>
          <p className="muted admin__wide">{t("grafana.verify_tls_help")}</p>
          <div className="admin__actions admin__wide">
            <Button variant="primary" type="submit" disabled={busy !== null}>
              <Save size={16} aria-hidden="true" />
              {t("grafana.save")}
            </Button>
            <Button
              disabled={busy !== null || !form.url}
              onClick={() => void run("test", async () => testNotice(await grafanaApi.test(body)))}
            >
              <PlugZap size={16} aria-hidden="true" />
              {t(busy === "test" ? "admin.testing" : "admin.test")}
            </Button>
            {view.configured && (
              <Button variant="ghost" disabled={busy !== null} onClick={remove}>
                <Trash2 size={16} aria-hidden="true" />
                {t("grafana.remove")}
              </Button>
            )}
          </div>
        </form>
        <NoticeLine notice={notice} />
      </div>
    </Panel>
  );
}
