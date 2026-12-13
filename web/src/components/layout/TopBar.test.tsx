import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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

it("picks the language from a menu behind an icon", async () => {
  const user = userEvent.setup();
  render(
    <I18nProvider>
      <TopBar title="Dashboard" theme="dark" onToggleTheme={() => {}} />
    </I18nProvider>,
  );
  const button = screen.getByRole("button", { name: "Language" });
  expect(button).toHaveTextContent(""); // the icon only
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  await user.click(button);
  expect(screen.getByRole("menuitemradio", { name: "English" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await user.click(screen.getByRole("menuitemradio", { name: "עברית" }));
  expect(document.documentElement.dir).toBe("rtl");
  expect(localStorage.getItem("lang")).toBe("he");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "שפה" }));
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
});
