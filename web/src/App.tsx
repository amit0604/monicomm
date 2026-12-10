import { useCallback, useState } from "react";
import { Construction } from "lucide-react";
import { AlertToaster } from "./components/layout/AlertToaster";
import { AppShell } from "./components/layout/AppShell";
import { MODULE_LIST } from "./components/layout/modules";
import { Button, EmptyState } from "./components/ui";
import { AnalyzerPage } from "./features/analyzer/AnalyzerPage";
import { AdminTabs } from "./features/admin/AdminTabs";
import { AuthGate } from "./features/auth/AuthGate";
import { ChatPage } from "./features/chat/ChatPage";
import type { ChatStart } from "./features/chat/subject";
import { DashboardPage } from "./features/dashboard/DashboardPage";
import { InvestigatorPage } from "./features/investigator/InvestigatorPage";
import { MapperPage } from "./features/mapper/MapperPage";
import { useCriticalIncidentToasts } from "./features/investigator/useIncidents";
import { CatchupTab } from "./features/pcap/CatchupTab";
import { I18nProvider, useI18n } from "./i18n";
import { useTheme } from "./lib/theme";
import { useHashRoute } from "./lib/useHashRoute";

function Shell() {
  const [route, navigate] = useHashRoute();
  const { theme, toggle } = useTheme();
  const { t, dir } = useI18n();
  const [incidentId, setIncidentId] = useState<string | null>(null);
  const [chatStart, setChatStart] = useState<ChatStart | null>(null);
  const module = MODULE_LIST.find((m) => m.id === route) ?? MODULE_LIST[1];
  const title = t(route === "admin" ? "nav.admin" : module.label);

  const openIncident = useCallback(
    (id: string) => {
      navigate("investigator");
      setIncidentId(id);
    },
    [navigate],
  );
  const openChat = useCallback(
    (start: ChatStart) => {
      setChatStart(start);
      navigate("chat");
    },
    [navigate],
  );
  const chatStarted = useCallback(() => setChatStart(null), []);
  useCriticalIncidentToasts(openIncident);

  function page() {
    switch (route) {
      case "admin":
        return <AdminTabs />;
      case "dashboard":
        return <DashboardPage />;
      case "chat":
        return <ChatPage start={chatStart} onStarted={chatStarted} />;
      case "analyzer":
        return <AnalyzerPage />;
      case "investigator":
        return (
          <InvestigatorPage selectedId={incidentId} onSelect={setIncidentId} onChat={openChat} />
        );
      case "mapper":
        return <MapperPage theme={theme} />;
      case "pcap":
        return <CatchupTab theme={theme} onChat={openChat} />;
      default:
        return (
          <EmptyState
            icon={<Construction size={28} />}
            title={t("placeholder.title", { module: t(module.label) })}
            body={t("placeholder.body")}
          >
            <Button variant="primary" onClick={() => navigate("chat")}>
              {t("placeholder.cta")}
            </Button>
          </EmptyState>
        );
    }
  }

  return (
    <>
      <AppShell
        active={route}
        title={title}
        theme={theme}
        onNavigate={navigate}
        onToggleTheme={toggle}
      >
        {page()}
      </AppShell>
      <AlertToaster theme={theme} dir={dir} />
    </>
  );
}

/** login=false is for tests of the shell itself. */
export default function App({ login = false }: { login?: boolean }) {
  return (
    <I18nProvider>
      {login ? (
        <AuthGate>
          <Shell />
        </AuthGate>
      ) : (
        <Shell />
      )}
    </I18nProvider>
  );
}
