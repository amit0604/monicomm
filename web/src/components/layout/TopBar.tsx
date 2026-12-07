import { Languages, Moon, Sun } from "lucide-react";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { Button } from "../ui";
import type { Theme } from "../../lib/theme";
import { setTimeRange, TOP_RANGES, useTimeRange, type TopRange } from "../../lib/timeRange";
import { Notifications } from "./Notifications";

const LABEL: Record<TopRange, MessageKey> = {
  "15m": "time.15m",
  "1h": "time.1h",
  "6h": "time.6h",
  "24h": "time.24h",
  "7d": "time.7d",
  "30d": "time.30d",
};

export function TopBar({
  title,
  theme,
  onToggleTheme,
}: {
  title: string;
  theme: Theme;
  onToggleTheme: () => void;
}) {
  const { t, toggleLocale } = useI18n();
  const range = useTimeRange();
  const themeLabel = t(theme === "dark" ? "topbar.themeToLight" : "topbar.themeToDark");

  return (
    <header className="topbar">
      <h1 className="topbar__title">{title}</h1>
      <div className="topbar__actions">
        <label className="visually-hidden" htmlFor="time-range">
          {t("topbar.timeRange")}
        </label>
        <select
          id="time-range"
          className="topbar__select"
          value={range}
          onChange={(e) => setTimeRange(e.target.value as TopRange)}
        >
          {TOP_RANGES.map((r) => (
            <option key={r} value={r}>
              {t(LABEL[r])}
            </option>
          ))}
        </select>
        <Button variant="ghost" title={t("topbar.direction")} onClick={toggleLocale}>
          <Languages size={16} aria-hidden="true" />
          {t("topbar.language")}
        </Button>
        <Button
          variant="ghost"
          iconOnly
          aria-label={themeLabel}
          title={themeLabel}
          onClick={onToggleTheme}
        >
          {theme === "dark" ? (
            <Sun size={16} aria-hidden="true" />
          ) : (
            <Moon size={16} aria-hidden="true" />
          )}
        </Button>
        <Notifications />
      </div>
    </header>
  );
}
