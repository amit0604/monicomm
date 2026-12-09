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

// the server whose models are listed: its address and kind, and a key typed for it
interface ModelsAt {
  url: string;
  provider: "ollama" | "openai";
  key: string | null;
}

interface Models {
  names: string[];
  error: boolean;
}

export function AdminPage() {
  const { t } = useI18n();
  const [view, setView] = useState<LLMView | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [llmKey, setLlmKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  // the server whose models are listed: the saved one, then whatever address was typed
  const [modelsAt, setModelsAt] = useState<ModelsAt | null>(null);
  const [models, setModels] = useState<Models | null>(null);
  const { busy, notice, setNotice, run } = useAction<"test" | "save" | "reset">();

  const load = useCallback(() => {
    setLoadError(null);
    llmApi.read().then(
      (v) => {
        setView(v);
        if (v.provider !== "gemini")
          setModelsAt({ url: v.base_url, provider: v.provider, key: null });
      },
      (e: unknown) => setLoadError(errorKey(e)),
    );
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (!modelsAt) return;
    let current = true;
    setModels(null);
    llmApi.models(modelsAt.url, modelsAt.provider, modelsAt.key).then(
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
  const openai = view.provider === "openai";
  const form: LLMForm = {
    provider: view.provider,
    base_url: view.base_url,
    model: view.model,
    gemini_model: view.gemini_model,
    api_key: apiKey.trim() || null,
    llm_key: openai ? llmKey.trim() || null : null,
    clear_llm_key: openai && clearKey && !llmKey.trim(),
  };
  const change = (patch: Partial<LLMView>) => {
    const next = { ...view, ...patch };
    setView(next);
    setNotice(null);
    if (patch.provider && next.provider !== "gemini")
      setModelsAt({
        url: next.base_url.trim(),
        provider: next.provider,
        key: llmKey.trim() || null,
      });
  };
  const listModels = () => {
    if (view.provider !== "gemini")
      setModelsAt({ url: view.base_url.trim(), provider: view.provider, key: form.llm_key });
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
      setLlmKey("");
      setClearKey(false);
      return { ok: true, key: "admin.saved" };
    });
  }

  function reset() {
    if (!window.confirm(t("admin.reset_confirm"))) return;
    void run("reset", async () => {
      setView(await llmApi.reset());
      setApiKey("");
      setLlmKey("");
      setClearKey(false);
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
            <label className="field">
              {t("admin.provider")}
              <select
                className="admin__control"
                value={view.provider}
                onChange={(e) => change({ provider: e.target.value as LLMView["provider"] })}
              >
                <option value="ollama">{t("admin.ollama")}</option>
                <option value="openai">{t("admin.openai")}</option>
                {(view.dev || gemini) && <option value="gemini">{t("admin.gemini")}</option>}
              </select>
            </label>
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
                  placeholder={openai ? "http://vllm:8000/v1" : "http://llm:11434"}
                  onChange={(e) => change({ base_url: e.target.value })}
                  onBlur={listModels}
                />
              </label>
            )}
            {openai && (
              <>
                <label className="field">
                  {t("admin.llm_key")}
                  <input
                    className="admin__control"
                    type="password"
                    dir="ltr"
                    autoComplete="new-password"
                    spellCheck={false}
                    maxLength={500}
                    disabled={!view.secret_key}
                    placeholder={
                      view.llm_key_source === "none"
                        ? t("admin.llm_key_optional")
                        : t("admin.key_keep")
                    }
                    aria-describedby="admin-llm-key-hint"
                    value={llmKey}
                    onChange={(e) => {
                      setLlmKey(e.target.value);
                      setNotice(null);
                    }}
                    onBlur={listModels}
                  />
                </label>
                <p id="admin-llm-key-hint" className="muted">
                  {t(
                    view.secret_key
                      ? `admin.llm_key_${view.llm_key_source}`
                      : "admin.llm_key_no_secret",
                  )}
                </p>
                {view.llm_key_source === "saved" && (
                  <label className="admin__check">
                    <input
                      type="checkbox"
                      checked={clearKey}
                      disabled={llmKey.trim() !== ""}
                      onChange={(e) => {
                        setClearKey(e.target.checked);
                        setNotice(null);
                      }}
                    />
                    {t("admin.llm_key_clear")}
                  </label>
                )}
              </>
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
