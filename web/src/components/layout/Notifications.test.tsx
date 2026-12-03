import { act, fireEvent, render, screen } from "@testing-library/react";
import { toast } from "sonner";
import { I18nProvider } from "../../i18n";
import { Notifications } from "./Notifications";

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const down = {
  id: "a1",
  severity: "critical",
  code: "device_unreachable",
  device_id: "d1",
  device_name: "DEMO-sw-1",
  opened_at: ago(5),
};
const hot = {
  ...down,
  id: "a2",
  severity: "warning",
  code: "high_temperature",
  device_id: "d2",
  device_name: "DEMO-fw-1",
};
const portDown = {
  ...down,
  id: "a3",
  code: "interface_down",
  device_id: "d3",
  device_name: "DEMO-rtr-1",
};

let alerts: unknown[] = [];
let status = 200;
const fetchMock = vi.fn(() =>
  Promise.resolve(new Response(JSON.stringify({ open_alerts: alerts }), { status })),
);

function renderBell() {
  render(
    <I18nProvider>
      <Notifications />
    </I18nProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("lang", "en");
  window.location.hash = "";
  alerts = [down, hot];
  status = 200;
  fetchMock.mockClear();
  vi.mocked(toast.error).mockClear();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Notifications", () => {
  it("counts unseen alerts on the bell and lists them when opened", async () => {
    renderBell();
    const bell = await screen.findByRole("button", { name: "Alerts: 2 new" });
    fireEvent.click(bell);

    expect(screen.getByRole("heading", { name: "Open alerts" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Device not responding\s*DEMO-sw-1/ }),
    ).toHaveTextContent("Critical");
    expect(
      screen.getByRole("button", { name: /Abnormal temperature\s*DEMO-fw-1/ }),
    ).toHaveTextContent("Warning");
    // Opening marks them seen, also after a reload.
    expect(await screen.findByRole("button", { name: "Alerts" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(JSON.parse(localStorage.getItem("monicomm.alerts.seen") ?? "[]")).toEqual(["a1", "a2"]);
  });

  it("opens the alert's device on the Dashboard and closes", async () => {
    renderBell();
    fireEvent.click(await screen.findByRole("button", { name: "Alerts: 2 new" }));
    fireEvent.click(screen.getByRole("button", { name: /Device not responding/ }));
    expect(window.location.hash).toBe("#/dashboard/device/d1");
    expect(screen.queryByRole("heading", { name: "Open alerts" })).not.toBeInTheDocument();
  });

  it("closes with Escape and says when there are no alerts", async () => {
    alerts = [];
    renderBell();
    const bell = await screen.findByRole("button", { name: "Alerts" });
    fireEvent.click(bell);
    expect(await screen.findByText("No open alerts")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("No open alerts")).not.toBeInTheDocument();
    expect(bell).toHaveFocus();
  });

  it("says when the alerts can't be loaded", async () => {
    status = 503;
    renderBell();
    fireEvent.click(screen.getByRole("button", { name: "Alerts" }));
    expect(await screen.findByText(/Can't load alerts/)).toBeInTheDocument();
  });

  it("toasts a critical alert that opens while the app is open, not the ones already open", async () => {
    // Catch the 30-second refresh and run it by hand (fake timers hang this test on Linux CI).
    const refreshes: Array<() => void> = [];
    const realSetInterval = globalThis.setInterval;
    vi.spyOn(globalThis, "setInterval").mockImplementation(((fn: () => void, ms?: number) => {
      if (ms === 30_000) {
        refreshes.push(fn);
        return 0 as unknown as ReturnType<typeof setInterval>;
      }
      return realSetInterval(fn, ms);
    }) as typeof setInterval);
    renderBell();
    await screen.findByRole("button", { name: "Alerts: 2 new" });
    expect(toast.error).not.toHaveBeenCalled();
    expect(refreshes).toHaveLength(1);

    alerts = [down, hot, portDown];
    act(() => refreshes[0]());
    await screen.findByRole("button", { name: "Alerts: 3 new" });
    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(
      "Interface down",
      expect.objectContaining({ description: "DEMO-rtr-1" }),
    );
  });
});
