import { useCallback, useEffect, useState } from "react";
import { EmptyState, ErrorState, Panel, Skeleton, Tag } from "../../components/ui";
import { useI18n } from "../../i18n";
import { ApiError, createReport, getReport, getTopology, listReports } from "./api";
import type { Report, ReportSummary } from "./api";
import { ChangeForm } from "./ChangeForm";
import { ImpactReport, RiskPill } from "./ImpactReport";
import "./analyzer.css";

interface Load<T> {
  data?: T;
  error?: unknown;
  loading: boolean;
}

// Loads once on mount; reload() fetches again and keeps the last data while it runs.
function useLoad<T>(load: () => Promise<T>) {
  const [state, setState] = useState<Load<T>>({ loading: true });
  const run = useCallback(async () => {
    try {
      setState({ data: await load(), loading: false });
    } catch (error) {
      setState((s) => ({ ...s, error, loading: false }));
    }
  }, [load]);
  useEffect(() => void run(), [run]);
  const reload = useCallback(() => {
    setState((s) => ({ ...s, error: undefined, loading: true }));
    void run();
  }, [run]);
  return { ...state, reload };
}

const status = (e: unknown) => (e instanceof ApiError ? e.status : 0);

export function AnalyzerPage() {
  const { t, absolute } = useI18n();
  const topo = useLoad(getTopology);
  const saved = useLoad(listReports);

  const [report, setReport] = useState<{
    data?: Report;
    error?: boolean;
    loading: boolean;
    retry?: () => void;
  }>({ loading: false });

  const show = useCallback((load: () => Promise<Report>, afterwards?: () => void) => {
    const go = () => {
      setReport({ loading: true });
      load().then(
        (data) => {
          setReport({ data, loading: false });
          afterwards?.();
        },
        () => setReport({ error: true, loading: false, retry: go }),
      );
    };
    go();
  }, []);

  let left;
  if (!topo.data && topo.loading)
    left = <Skeleton rows={5} label={t("analyzer.loadingTopology")} />;
  else if (!topo.data)
    left = (
      <ErrorState
        message={status(topo.error) === 503 ? t("analyzer.noSource") : t("analyzer.topologyFailed")}
        onRetry={topo.reload}
        retryLabel={t("analyzer.retry")}
      />
    );
  else
    left = (
      <ChangeForm
        topology={topo.data}
        busy={report.loading}
        onSimulate={(changes) => show(() => createReport(changes), saved.reload)}
      />
    );

  let main;
  if (report.loading) main = <Skeleton rows={6} label={t("analyzer.loadingReport")} />;
  else if (report.error)
    main = (
      <ErrorState
        message={t("analyzer.reportFailed")}
        onRetry={report.retry}
        retryLabel={t("analyzer.retry")}
      />
    );
  else if (report.data) main = <ImpactReport report={report.data} />;
  else main = <EmptyState title={t("analyzer.noReport")} body={t("analyzer.noReportBody")} />;

  return (
    <div className="analyzer">
      <Panel title={t("analyzer.plan")} className="analyzer__plan">
        {left}
      </Panel>
      <div className="analyzer__main">
        <Panel title={t("analyzer.report")}>{main}</Panel>
        <Panel title={t("analyzer.saved")}>
          <SavedList
            {...saved}
            selectedId={report.data?.id}
            onOpen={(id) => show(() => getReport(id))}
            absolute={absolute}
          />
        </Panel>
      </div>
    </div>
  );
}

function SavedList({
  data,
  error,
  loading,
  reload,
  selectedId,
  onOpen,
  absolute,
}: Load<ReportSummary[]> & {
  reload: () => void;
  selectedId?: string;
  onOpen: (id: string) => void;
  absolute: (iso: string) => string;
}) {
  const { t } = useI18n();
  if (!data && loading) return <Skeleton rows={3} label={t("analyzer.loadingSaved")} />;
  if (!data || error)
    return (
      <ErrorState
        message={t("analyzer.savedFailed")}
        onRetry={reload}
        retryLabel={t("analyzer.retry")}
      />
    );
  if (data.length === 0)
    return <EmptyState title={t("analyzer.noSaved")} body={t("analyzer.noSavedBody")} />;
  return (
    <ul className="saved">
      {data.map((r) => (
        <li key={r.id}>
          <button
            type="button"
            className="saved__row"
            aria-current={r.id === selectedId ? "true" : undefined}
            onClick={() => onOpen(r.id)}
          >
            <RiskPill risk={r.risk} />
            <span className="saved__title">{r.title}</span>
            {r.source === "demo" && <Tag muted>{t("analyzer.demo")}</Tag>}
            <time className="muted num" dateTime={r.created_at}>
              {absolute(r.created_at)}
            </time>
          </button>
        </li>
      ))}
    </ul>
  );
}
