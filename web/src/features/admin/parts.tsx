import { Copy, KeyRound } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button, StatusPill, type Status } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import type { Health } from "./api";
import { errorKey } from "./useAction";

const HEALTH: Record<Health, { status: Status; label: MessageKey }> = {
  ok: { status: "ok", label: "sources.health.ok" },
  warning: { status: "warning", label: "sources.health.warning" },
  critical: { status: "critical", label: "sources.health.critical" },
  never: { status: "neutral", label: "sources.health.never" },
};

/** Whether data is arriving, as color + icon + text (section 6A). */
export function HealthPill({ health, lastSeen }: { health: Health; lastSeen: string | null }) {
  const { t, relative } = useI18n();
  const { status, label } = HEALTH[health];
  return (
    <span className="admin__health">
      <StatusPill status={status} label={t(label)} />
      {lastSeen && <span className="muted">{relative(lastSeen)}</span>}
    </span>
  );
}

/** A secret shown once, right after it was made. */
export function TokenOnce({
  label,
  token,
  onDone,
}: {
  label: string;
  token: string;
  onDone: () => void;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <div className="admin__token" role="status">
      <p>
        <KeyRound size={16} aria-hidden="true" /> {label}
      </p>
      <code dir="ltr" className="admin__secret">
        {token}
      </code>
      <p className="muted">{t("sources.token_once")}</p>
      <div className="admin__actions">
        <Button
          size="sm"
          onClick={() => {
            void navigator.clipboard?.writeText(token).then(() => setCopied(true));
          }}
        >
          <Copy size={16} aria-hidden="true" />
          {t(copied ? "sources.copied" : "sources.copy")}
        </Button>
        <Button size="sm" variant="primary" onClick={onDone}>
          {t("sources.token_done")}
        </Button>
      </div>
    </div>
  );
}

/** Loads once on mount; `reload` loads again. */
export function useLoaded<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const reload = useCallback(() => {
    setError(null);
    load().then(setData, (e: unknown) => setError(errorKey(e)));
  }, [load]);
  useEffect(reload, [reload]);
  return { data, error, reload };
}
