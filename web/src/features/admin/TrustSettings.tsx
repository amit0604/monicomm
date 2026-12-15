import { ShieldCheck, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import { Button, ErrorState, Panel, Skeleton, StatusPill } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { trustApi, type TrustedCertificate } from "./api";
import { errorKey, NoticeLine, useAction } from "./useAction";
import "./admin.css";

const BEGIN = "-----BEGIN CERTIFICATE-----";

/** A certificate file as PEM text: PEM as is; DER (binary .cer / .crt) wrapped as PEM. */
export async function fileToPem(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const text = new TextDecoder("ascii").decode(bytes);
  if (text.includes(BEGIN)) return text;
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  const lines = btoa(binary).match(/.{1,64}/g) ?? [];
  return `${BEGIN}\n${lines.join("\n")}\n-----END CERTIFICATE-----\n`;
}

/**
 * Admin > Data sources > Trusted certificates: the site's own certificate authorities, so the api
 * can check the certificates of Grafana, the AI server, SSO and LDAP signed by them.
 */
export function TrustSettings() {
  const { t } = useI18n();
  const [certs, setCerts] = useState<TrustedCertificate[] | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [pem, setPem] = useState("");
  const { busy, notice, run } = useAction<"save" | "remove">();

  const load = useCallback(() => {
    setLoadError(null);
    trustApi.get().then(
      (r) => setCerts(r.certificates),
      (e: unknown) => setLoadError(errorKey(e)),
    );
  }, []);
  useEffect(load, [load]);

  if (loadError)
    return (
      <Panel title={t("trust.title")}>
        <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />
      </Panel>
    );
  if (!certs) return <Skeleton />;

  const save = (e: FormEvent) => {
    e.preventDefault();
    void run("save", async () => {
      const r = await trustApi.save(pem);
      setCerts(r.certificates);
      setPem("");
      return { ok: true, key: "trust.saved", vars: { n: r.certificates.length } };
    });
  };
  const pick = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) setPem(await fileToPem(file));
  };
  const remove = () => {
    if (!window.confirm(t("trust.confirm_remove"))) return;
    void run("remove", async () => {
      await trustApi.remove();
      setCerts([]);
      return { ok: true, key: "trust.removed" };
    });
  };

  return (
    <Panel
      title={t("trust.title")}
      actions={
        <StatusPill
          status={certs.length ? "ok" : "neutral"}
          label={certs.length ? t("trust.count", { n: certs.length }) : t("trust.none")}
        />
      }
    >
      <div className="admin">
        <p className="muted">{t("trust.intro")}</p>
        {certs.length > 0 && (
          <ul className="admin__certs" aria-label={t("trust.list")}>
            {certs.map((c) => (
              <li key={c.serial + c.subject}>
                <ShieldCheck size={16} aria-hidden="true" />
                <bdi className="mono">{c.subject}</bdi>
                <span className="muted">
                  {t("trust.issued_by", { issuer: c.issuer })} ·{" "}
                  {t("trust.until", { when: c.not_after })}
                </span>
              </li>
            ))}
          </ul>
        )}
        <form className="admin__grid" onSubmit={save} aria-label={t("trust.title")}>
          <label className="field admin__wide">
            {t("trust.pem")}
            <textarea
              className="admin__control mono"
              dir="ltr"
              rows={5}
              spellCheck={false}
              placeholder={`${BEGIN}\n…\n-----END CERTIFICATE-----`}
              value={pem}
              onChange={(e) => setPem(e.target.value)}
            />
            <span className="muted">{t("trust.pem_help")}</span>
          </label>
          <div className="admin__actions admin__wide">
            <Button variant="primary" type="submit" disabled={busy !== null || !pem.trim()}>
              <ShieldCheck size={16} aria-hidden="true" />
              {t("trust.save")}
            </Button>
            <label className="btn btn--secondary">
              <Upload size={16} aria-hidden="true" />
              {t("trust.file")}
              <input
                type="file"
                accept=".pem,.crt,.cer,.der"
                className="visually-hidden"
                onChange={(e) => void pick(e)}
              />
            </label>
            {certs.length > 0 && (
              <Button variant="ghost" disabled={busy !== null} onClick={remove}>
                <Trash2 size={16} aria-hidden="true" />
                {t("trust.remove")}
              </Button>
            )}
          </div>
        </form>
        <NoticeLine notice={notice} />
      </div>
    </Panel>
  );
}
