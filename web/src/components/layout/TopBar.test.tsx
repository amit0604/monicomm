import { act, fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { getTimeRange, setTimeRange } from "../../lib/timeRange";
import { TopBar } from "./TopBar";

beforeEach(() => {
  localStorage.setItem("lang", "en");
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response("[]", { status: 200 }))),
  );
});
afterEach(() => vi.unstubAllGlobals());

it("drives the shared time range and shows changes made elsewhere", () => {
  render(
    <I18nProvider>
      <TopBar title="Dashboard" theme="dark" onToggleTheme={() => {}} />
    </I18nProvider>,
  );
  const picker = screen.getByRole("combobox", { name: "Time range" });
  fireEvent.change(picker, { target: { value: "30d" } });
  expect(getTimeRange()).toBe("30d");
  expect(sessionStorage.getItem("time-range")).toBe("30d");
  act(() => setTimeRange("15m")); // e.g. a dashboard opened with its saved range
  expect(picker).toHaveValue("15m");
});
