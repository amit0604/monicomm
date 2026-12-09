import { FileUp, Upload } from "lucide-react";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Button, StatusPill } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { devicesApi, type Collector, type ImportResult } from "./api";
import { errorKey } from "./useAction";

/** Same limit as the API (MAX_IMPORT_CHARS): about 2000 rows. */
const MAX_CHARS = 500_000;
const ROW_ERRORS = [
  "invalid_ip",
  "invalid_name",
  "invalid_vendor",
  "invalid_role",
  "invalid_poller",
  "invalid_credential_profile",
  "unknown_poller",
] as const;

function rowError(code: string): MessageKey {
  const known = ROW_ERRORS.find((c) => c === code);
  return known ? `sources.import_err_${known}` : "sources.import_err_invalid";
}

/**
 * Add many devices at once from CSV text or a file (the SNMP collector's inventory/devices.csv
 * works as is). Rows whose IP is already listed are skipped; bad rows are listed by line.
 */
export function DeviceImport({ pollers, onDone }: { pollers: Collector[]; onDone: () => void }) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [poller, setPoller] = useState("");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [failure, setFailure] = useState<MessageKey | null>(null);

  async function readFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setResult(null);
    if (file.size > MAX_CHARS) {
      setFailure("sources.import_too_big");
      return;
    }
    setFailure(null);
    setText(await file.text());
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setFailure(null);
    setResult(null);
    try {
      const res = await devicesApi.importCsv(text, poller);
      setResult(res);
      if (res.added) onDone();
      if (!res.errors.length) setText("");
    } catch (err) {
      setFailure(errorKey(err));
    }
    setBusy(false);
  }

  const tooBig = text.length > MAX_CHARS;
  return (
    <form className="admin__grid" onSubmit={(e) => void submit(e)} aria-label={t("sources.import")}>
      <h3 className="admin__subtitle">{t("sources.import")}</h3>
      <p className="muted admin__wide">{t("sources.import_intro")}</p>
      <label className="field admin__wide">
        {t("sources.import_text")}
        <textarea
          className="admin__control admin__csv"
          dir="ltr"
          rows={6}
          spellCheck={false}
          placeholder={
            "name,ip,vendor,role,credential_profile\ncore-sw-01,10.0.0.1,cisco,switch,snmp_ro"
          }
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <label className="field">
        {t("sources.import_poller")}
        <select
          className="admin__control"
          value={poller}
          onChange={(e) => setPoller(e.target.value)}
        >
          <option value="">{t("sources.not_polled")}</option>
          {pollers.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <div className="admin__actions admin__wide">
        <input
          ref={fileInput}
          type="file"
          accept=".csv,text/csv,text/plain"
          className="visually-hidden"
          tabIndex={-1}
          aria-hidden="true"
          onChange={(e) => void readFile(e)}
        />
        <Button onClick={() => fileInput.current?.click()}>
          <FileUp size={16} aria-hidden="true" />
          {t("sources.import_file")}
        </Button>
        <Button variant="primary" type="submit" disabled={busy || !text.trim() || tooBig}>
          <Upload size={16} aria-hidden="true" />
          {t("sources.import_go")}
        </Button>
      </div>
      {(failure || tooBig) && (
        <div role="alert" className="admin__wide">
          <StatusPill status="critical" label={t(failure ?? "sources.import_too_big")} />
        </div>
      )}
      {result && (
        <div role="status" className="admin__wide">
          <StatusPill
            status={result.errors.length ? "warning" : "ok"}
            label={t("sources.import_result", {
              added: result.added,
              skipped: result.skipped.length,
              errors: result.errors.length,
            })}
          />
          {result.skipped.length > 0 && (
            <p className="muted">
              {t("sources.import_skipped", {
                ips: result.skipped.map((s) => s.ip).join(", "),
              })}
            </p>
          )}
          {result.errors.length > 0 && (
            <ul className="admin__import-errors">
              {result.errors.map((r) => (
                <li key={r.line}>
                  {t("sources.import_line", { line: r.line })}: {t(rowError(r.error))}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </form>
  );
}
