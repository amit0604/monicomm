import { useState, type KeyboardEvent, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { AdminPage } from "./AdminPage";
import { AdminUsers } from "./AdminUsers";
import { DataSources } from "./DataSources";
import { LoginMethods } from "./LoginMethods";
import { McpSettings } from "./McpSettings";
import { Teams } from "./Teams";
import "./admin.css";

type Tab = "access" | "teams" | "sources" | "mcp";
const TABS: { id: Tab; label: MessageKey }[] = [
  { id: "access", label: "admin.tab.access" },
  { id: "teams", label: "admin.tab.teams" },
  { id: "sources", label: "admin.tab.sources" },
  { id: "mcp", label: "admin.tab.mcp" },
];

function content(tab: Tab): ReactNode {
  switch (tab) {
    case "access":
      return (
        <>
          <AdminPage />
          <AdminUsers />
          <LoginMethods />
        </>
      );
    case "teams":
      return <Teams />;
    case "sources":
      return <DataSources />;
    case "mcp":
      return <McpSettings />;
  }
}

/** The Admin page: access and AI, teams, data sources, MCP. Keyboard: arrow keys move between tabs. */
export function AdminTabs() {
  const { t } = useI18n();
  const [tab, setTab] = useState<Tab>("access");

  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const rtl = getComputedStyle(e.currentTarget).direction === "rtl";
    const step = (e.key === "ArrowRight") !== rtl ? 1 : -1;
    const next = TABS[(TABS.findIndex((x) => x.id === tab) + step + TABS.length) % TABS.length];
    setTab(next.id);
    e.currentTarget.querySelector<HTMLButtonElement>(`#admin-tab-${next.id}`)?.focus();
  }

  return (
    <div className="page">
      <div className="tabs" role="tablist" aria-label={t("nav.admin")} onKeyDown={onKey}>
        {TABS.map((x) => (
          <button
            key={x.id}
            id={`admin-tab-${x.id}`}
            type="button"
            role="tab"
            className="tabs__item"
            aria-selected={tab === x.id}
            aria-controls="admin-panel"
            tabIndex={tab === x.id ? 0 : -1}
            onClick={() => setTab(x.id)}
          >
            {t(x.label)}
          </button>
        ))}
      </div>
      <div id="admin-panel" className="page" role="tabpanel" aria-labelledby={`admin-tab-${tab}`}>
        {content(tab)}
      </div>
    </div>
  );
}
