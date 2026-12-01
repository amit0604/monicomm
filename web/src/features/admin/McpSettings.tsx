import { Plus, PlugZap, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  Button,
  EmptyState,
  ErrorState,
  Panel,
  Skeleton,
  StatusPill,
  Tag,
} from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { mcpApi, type AccessToken, type McpServer } from "./api";
import { TokenOnce } from "./parts";
import { errorKey, NoticeLine, useAction } from "./useAction";
import "./admin.css";

const NEW_SERVER = { id: "", name: "", url: "", token: "" };
const TEST_ERRORS = new Set(["external_url", "unreachable"]);

/** MCP servers whose read-only tools the Chat AI may use. */
export function McpServers() {
  const { t, relative } = useI18n();
  const [data, setData] = useState<{ servers: McpServer[]; secret_key: boolean } | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [form, setForm] = useState(NEW_SERVER);
  const { busy, notice, run } = useAction<"test" | "save" | "change">();

  const load = useCallback(() => {
    setLoadError(null);
    mcpApi.list().then(setData, (e: unknown) => setLoadError(errorKey(e)));
  }, []);
  useEffect(load, [load]);

  if (loadError)
    return <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />;
  if (!data) return <Skeleton />;

  const tested = (r: { ok: boolean; error?: string; tools?: number; read_only?: number }) =>
    r.ok
      ? {
          ok: true,
          key: "mcp.test_ok" as MessageKey,
          vars: { tools: r.tools ?? 0, read_only: r.read_only ?? 0 },
        }
      : {
          ok: false,
          key: `mcp.error.${r.error && TEST_ERRORS.has(r.error) ? r.error : "failed"}` as MessageKey,
        };

  const test = () =>
    run("test", async () => tested(await mcpApi.test(form.url, form.token || null)));

  function add(e: FormEvent) {
    e.preventDefault();
    void run("save", async () => {
      await mcpApi.add({ ...form, token: form.token || null, enabled: true });
      setForm(NEW_SERVER);
      load();
      return { ok: true, key: "mcp.added" };
    });
  }

  const refresh = (s: McpServer) =>
    void run("change", async () => {
      const r = await mcpApi.refresh(s.id);
      load();
      return tested(r);
    });
  const toggleTool = (s: McpServer, tool: string, enabled: boolean) =>
    void run("change", async () => {
      await mcpApi.switchTool(s.id, tool, enabled);
      load();
      return { ok: true, key: "sources.saved" };
    });
  const toggleServer = (s: McpServer) =>
    void run("change", async () => {
      await mcpApi.update(s.id, { name: s.name, url: s.url, enabled: !s.enabled, token: null });
      load();
      return { ok: true, key: "sources.saved" };
    });
  const remove = (s: McpServer) => {
    if (!window.confirm(t("sources.remove_confirm", { name: s.name }))) return;
    void run("change", async () => {
      await mcpApi.remove(s.id);
      load();
      return { ok: true, key: "sources.removed" };
    });
  };

  return (
    <Panel title={t("mcp.servers")}>
      <div className="admin__form">
        <p className="muted">{t("mcp.servers_intro")}</p>
        {data.servers.length === 0 && (
          <EmptyState title={t("mcp.no_servers")} body={t("mcp.no_servers_body")} />
        )}
        {data.servers.map((s) => (
          <section key={s.id} className="admin__card" aria-label={s.name}>
            <div className="admin__card-head">
              <div>
                <bdi className="admin__card-title">{s.name}</bdi>
                <div className="muted mono" dir="ltr">
                  {s.url}
                </div>
              </div>
              <StatusPill
                status={s.enabled ? "ok" : "neutral"}
                label={t(s.enabled ? "admin.auth.on" : "admin.auth.off")}
              />
            </div>
            <p className="muted">
              {s.has_token ? t("mcp.has_token") : t("mcp.no_token")}
              {s.refreshed_at && ` · ${t("mcp.refreshed", { when: relative(s.refreshed_at) })}`}
            </p>
            {s.tools.length === 0 ? (
              <p className="muted">{t("mcp.no_tools")}</p>
            ) : (
              <ul className="admin__list" aria-label={t("mcp.tools", { name: s.name })}>
                {s.tools.map((tool) => (
                  <li key={tool.name}>
                    <label className="admin__check">
                      <input
                        type="checkbox"
                        checked={tool.enabled}
                        disabled={!tool.read_only || busy !== null}
                        onChange={(e) => toggleTool(s, tool.name, e.target.checked)}
                      />
                      <span>
                        <span className="mono" dir="ltr">
                          {tool.name}
                        </span>
                        {tool.description && <span className="muted"> · {tool.description}</span>}
                      </span>
                    </label>
                    {tool.read_only ? (
                      <Tag>{t("mcp.read_only")}</Tag>
                    ) : (
                      <StatusPill status="warning" label={t("mcp.not_read_only")} />
                    )}
                  </li>
                ))}
              </ul>
            )}
            <div className="admin__actions">
              <Button size="sm" disabled={busy !== null} onClick={() => refresh(s)}>
                <RefreshCw size={16} aria-hidden="true" />
                {t("mcp.refresh")}
              </Button>
              <Button size="sm" disabled={busy !== null} onClick={() => toggleServer(s)}>
                {t(s.enabled ? "mcp.turn_off" : "mcp.turn_on")}
              </Button>
              <Button size="sm" variant="danger" disabled={busy !== null} onClick={() => remove(s)}>
                <Trash2 size={16} aria-hidden="true" />
                {t("mcp.remove")}
              </Button>
            </div>
          </section>
        ))}
        <form className="admin__grid" onSubmit={add} aria-label={t("mcp.add_server")}>
          <h3 className="admin__subtitle">{t("mcp.add_server")}</h3>
          <label className="field">
            {t("mcp.server_id")}
            <input
              className="admin__control"
              dir="ltr"
              required
              pattern="[a-z0-9][a-z0-9-]{0,62}"
              placeholder="netbox"
              value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })}
            />
          </label>
          <label className="field">
            {t("sources.name")}
            <input
              className="admin__control"
              required
              maxLength={80}
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label className="field admin__wide">
            {t("mcp.url")}
            <input
              className="admin__control"
              dir="ltr"
              required
              maxLength={300}
              placeholder="http://mcp.corp.internal/mcp"
              value={form.url}
              onChange={(e) => setForm({ ...form, url: e.target.value })}
            />
          </label>
          <label className="field admin__wide">
            {t("mcp.token")}
            <input
              className="admin__control"
              type="password"
              dir="ltr"
              autoComplete="new-password"
              maxLength={2000}
              disabled={!data.secret_key}
              placeholder={data.secret_key ? "" : t("mcp.no_secret_key")}
              value={form.token}
              onChange={(e) => setForm({ ...form, token: e.target.value })}
            />
          </label>
          <div className="admin__actions admin__wide">
            <Button variant="primary" type="submit" disabled={busy !== null}>
              <Plus size={16} aria-hidden="true" />
              {t("sources.add")}
            </Button>
            <Button disabled={busy !== null || !form.url} onClick={() => void test()}>
              <PlugZap size={16} aria-hidden="true" />
              {t(busy === "test" ? "admin.testing" : "admin.test")}
            </Button>
          </div>
        </form>
        <NoticeLine notice={notice} />
      </div>
    </Panel>
  );
}

/** Access tokens for AI clients that use Monicomm's own MCP server. */
export function McpAccess() {
  const { t, relative } = useI18n();
  const [tokens, setTokens] = useState<AccessToken[] | null>(null);
  const [endpoint, setEndpoint] = useState("");
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [name, setName] = useState("");
  const [made, setMade] = useState<{ name: string; token: string } | null>(null);
  const { busy, notice, run } = useAction<"add" | "remove">();

  const load = useCallback(() => {
    setLoadError(null);
    mcpApi.tokens().then(setTokens, (e: unknown) => setLoadError(errorKey(e)));
    mcpApi.list().then(
      (r) => setEndpoint(r.endpoint),
      () => undefined,
    );
  }, []);
  useEffect(load, [load]);

  if (loadError)
    return <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />;
  if (!tokens) return <Skeleton />;

  function add(e: FormEvent) {
    e.preventDefault();
    void run("add", async () => {
      const r = await mcpApi.addToken(name);
      setMade({ name: r.name, token: r.token });
      setName("");
      load();
      return { ok: true, key: "mcp.token_made" };
    });
  }
  const revoke = (tk: AccessToken) => {
    if (!window.confirm(t("mcp.revoke_confirm", { name: tk.name }))) return;
    void run("remove", async () => {
      await mcpApi.removeToken(tk.id);
      load();
      return { ok: true, key: "mcp.revoked" };
    });
  };

  return (
    <Panel title={t("mcp.access")}>
      <div className="admin__form">
        <p className="muted">{t("mcp.access_intro")}</p>
        {endpoint && (
          <p className="admin__note">
            {t("mcp.endpoint")}{" "}
            <code dir="ltr" className="admin__secret">
              {endpoint}
            </code>
          </p>
        )}
        {made && (
          <TokenOnce
            label={t("mcp.token_for", { name: made.name })}
            token={made.token}
            onDone={() => setMade(null)}
          />
        )}
        {tokens.length === 0 ? (
          <p className="muted">{t("mcp.no_access_tokens")}</p>
        ) : (
          <ul className="admin__list" aria-label={t("mcp.access")}>
            {tokens.map((tk) => (
              <li key={tk.id}>
                <span>
                  <bdi>{tk.name}</bdi>{" "}
                  <span className="muted">
                    {t("mcp.created", { when: relative(tk.created_at) })}
                  </span>
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  iconOnly
                  aria-label={t("mcp.revoke", { name: tk.name })}
                  title={t("mcp.revoke", { name: tk.name })}
                  disabled={busy !== null}
                  onClick={() => revoke(tk)}
                >
                  <Trash2 size={16} aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        )}
        <form className="admin__grid" onSubmit={add} aria-label={t("mcp.add_token")}>
          <label className="field">
            {t("mcp.token_name")}
            <input
              className="admin__control"
              required
              maxLength={80}
              placeholder={t("mcp.token_name_hint")}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <div className="admin__actions admin__end">
            <Button variant="primary" type="submit" disabled={busy !== null}>
              <Plus size={16} aria-hidden="true" />
              {t("mcp.add_token")}
            </Button>
          </div>
        </form>
        <NoticeLine notice={notice} />
      </div>
    </Panel>
  );
}

export function McpSettings() {
  return (
    <div className="admin">
      <McpServers />
      <McpAccess />
    </div>
  );
}
