import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast } from "sonner";
import { I18nProvider } from "../../i18n";
import { AlertToaster } from "./AlertToaster";

it("acknowledges every pop-up at once, when there are several", async () => {
  localStorage.setItem("lang", "en");
  render(
    <I18nProvider>
      <AlertToaster theme="light" dir="ltr" />
    </I18nProvider>,
  );
  act(() => void toast.error("Link down", { duration: Infinity }));
  expect(await screen.findByText("Link down")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Acknowledge all/ })).toBeNull();

  act(() => void toast.error("Fan failed", { duration: Infinity }));
  fireEvent.click(await screen.findByRole("button", { name: "Acknowledge all (2)" }));
  await waitFor(() => {
    expect(screen.queryByText("Link down")).toBeNull();
    expect(screen.queryByText("Fan failed")).toBeNull();
    expect(screen.queryByRole("button", { name: /Acknowledge all/ })).toBeNull();
  });
});
