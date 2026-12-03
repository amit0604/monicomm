import { PlugZap, Save, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button, ErrorState, Panel, Skeleton, StatusPill } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { llmApi, type LLMForm, type LLMView } from "./api";
import { errorKey, NoticeLine, useAction } from "./useAction";
import "./admin.css";

const KEY_LABEL: Record<LLMView["key_source"], MessageKey> = {
  none: "admin.key_none",
  env: "admin.key_env",
  saved: "admin.key_saved",
};

interface Models {
  names: string[];
  error: boolean;
}

export function AdminPage() {
  const { t } = useI18n();
  const [view, setView] = useState<LLMView | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [apiKey, setApiKey] = useState("");
  // the Ollama server whose models are listed: the saved one, then whatever address was typed
  const [modelsAt, setModelsAt] = useState("");
  const [models, setModels] = useState<Models | null>(null);
  const { busy, notice, setNotice, run } = useAction<"test" | "save" | "reset">();

  const load = useCallback(() => {
    setLoadError(null);
    llmApi.read().then(
      (v) => {
        setView(v);
        setModelsAt(v.base_url);
      },
      (e: unknown) => setLoadError(errorKey(e)),
    );
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (!modelsAt) return;
    let current = true;
    setModels(null);
    llmApi.models(modelsAt).then(
      ({ models: names, error }) => current && setModels({ names, error: error !== null }),
      () => current && setModels({ names: [], error: true }),
    );
    return () => {
      current = false;
    };
  }, [modelsAt]);

  if (loadError)
    return <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />;
  if (!view) return <Skeleton />;

  const gemini = view.provider === "gemini";
  const form: LLMForm = {
    provider: view.provider,
    base_url: view.base_url,
    model: view.model,
    gemini_model: view.gemini_model,
    api_key: apiKey.trim() || null,
  };
  const change = (patch: Partial<LLMView>) => {
    setView({ ...view, ...patch });
    setNotice(null);
  };

  const test = () =>
    run("test", async () => {
      const { ok, error } = await llmApi.test(form);
      return ok
        ? { ok, key: "admin.test_ok" }
        : { ok, key: `admin.error.${error ?? "unavailable"}` };
    });

  function save(e: FormEvent) {
    e.preventDefault();
    void run("save", async () => {
      setView(await llmApi.save(form));
      setApiKey("");
      return { ok: true, key: "admin.saved" };
    });
  }

  function reset() {
    if (!window.confirm(t("admin.reset_confirm"))) return;
    void run("reset", async () => {
      setView(await llmApi.reset());
      setApiKey("");
      return { ok: true, key: "admin.was_reset" };
    });
  }

  return (
    <div className="admin">
      <Panel
        title={t("admin.title")}
        actions={
          <StatusPill
            status={view.key_source === "none" ? "warning" : "ok"}
            label={t(KEY_LABEL[view.key_source])}
          />
        }
      >
        <form className="admin__form" onSubmit={save}>
          <p className="muted">{t(view.dev ? "admin.dev" : "admin.prod")}</p>
          {import.meta.env.VITE_CHAT_BACKEND !== "api" && <p>{t("admin.mock")}</p>}
          {/* Locked while a request runs, so what is on screen is what was sent. */}
          <fieldset className="admin__fields" disabled={busy !== null}>
            {view.dev && (
              <label className="field">
                {t("admin.provider")}
                <select
                  className="admin__control"
                  value={view.provider}
                  onChange={(e) => change({ provider: e.target.value as LLMView["provider"] })}
                >
                  <option value="gemini">{t("admin.gemini")}</option>
                  <option value="ollama">{t("admin.ollama")}</option>
                </select>
              </label>
            )}
            {gemini ? (
              <label className="field">
                {t("admin.key")}
                <input
                  className="admin__control"
                  type="password"
                  dir="ltr"
                  autoComplete="new-password"
                  spellCheck={false}
                  maxLength={500}
                  required={view.key_source === "none"}
                  placeholder={view.key_source === "none" ? "" : t("admin.key_keep")}
                  value={apiKey}
                  onChange={(e) => {
                    setApiKey(e.target.value);
                    setNotice(null);
                  }}
                />
              </label>
            ) : (
              <label className="field">
                {t("admin.url")}
                <input
                  className="admin__control"
                  dir="ltr"
                  required
                  maxLength={300}
                  value={view.base_url}
                  onChange={(e) => change({ base_url: e.target.value })}
                  onBlur={() => setModelsAt(view.base_url.trim())}
                />
              </label>
            )}
            <label className="field">
              {t("admin.model")}
              <input
                className="admin__control"
                dir="ltr"
                required
                maxLength={100}
                list={gemini ? undefined : "admin-models"}
                aria-describedby={gemini ? undefined : "admin-models-hint"}
                value={gemini ? view.gemini_model : view.model}
                onChange={(e) =>
                  change(gemini ? { gemini_model: e.target.value } : { model: e.target.value })
                }
              />
            </label>
            {!gemini && models && (
              <>
                <datalist id="admin-models">
                  {models.names.map((name) => (
                    <option key={name} value={name} />
                  ))}
                </datalist>
                <p id="admin-models-hint" className="muted">
                  {models.error
                    ? t("admin.models_error")
                    : models.names.length
                      ? t("admin.models_found", { n: models.names.length })
                      : t("admin.models_none")}
                </p>
              </>
            )}
            <div className="admin__actions">
              <Button variant="primary" type="submit">
                <Save size={16} aria-hidden="true" />
                {t("admin.save")}
              </Button>
              <Button onClick={() => void test()}>
                <PlugZap size={16} aria-hidden="true" />
                {t(busy === "test" ? "admin.testing" : "admin.test")}
              </Button>
              {view.saved && (
                <Button variant="danger" onClick={reset}>
                  <Trash2 size={16} aria-hidden="true" />
                  {t("admin.reset")}
                </Button>
              )}
            </div>
          </fieldset>
          <NoticeLine notice={notice} />
        </form>
      </Panel>
    </div>
  );
}
