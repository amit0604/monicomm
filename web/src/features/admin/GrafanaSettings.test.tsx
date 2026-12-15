import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { I18nProvider } from "../../i18n";
import { GrafanaSettings, testNotice } from "./GrafanaSettings";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: { method: string; url: string; body: unknown }[] = [];
let saved: Record<string, unknown> | null = null;

beforeEach(() => {
  calls = [];
  saved = null;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, url, body });
      if (url.endsWith("/test"))
        return Promise.resolve(json({ ok: true, version: "11.3.0", dashboards: 4 }));
      if (method === "PUT") {
        saved = { ...body, token: undefined, configured: true, has_token: true, secret_key: true };
        return Promise.resolve(json(saved));
      }
      return Promise.resolve(json(saved ?? { configured: false, secret_key: true }));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

it("saves the connection, tests it and never shows the token", async () => {
  render(
    <I18nProvider>
      <GrafanaSettings />
    </I18nProvider>,
  );
  expect(await screen.findByText("Not set up")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Grafana address (from the Monicomm server)"), {
    target: { value: "http://grafana:3000" },
  });
  fireEvent.change(screen.getByLabelText(/^Service account token/), {
    target: { value: "glsa_secret" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  expect(
    await screen.findByText("Connected to Grafana 11.3.0: 4 dashboards visible."),
  ).toBeTruthy();
  expect(calls.at(-1)).toMatchObject({ method: "POST", body: { url: "http://grafana:3000" } });

  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Grafana connection saved.")).toBeTruthy();
  expect(calls.at(-1)?.body).toMatchObject({ token: "glsa_secret", embed: true });
  await waitFor(() => expect(screen.getByText("Connected")).toBeTruthy());
  const token = screen.getByLabelText(/^Service account token/) as HTMLInputElement;
  expect(token.value).toBe(""); // the saved token is never sent back
  expect(token.placeholder).toBe("Saved (leave empty to keep it)");
});

it("turns test errors into messages", () => {
  expect(testNotice({ ok: false, error: "unauthorized" }).key).toBe("grafana.error.unauthorized");
  expect(testNotice({ ok: false, error: "weird" }).key).toBe("grafana.error.failed");
  expect(testNotice({ ok: true }).vars).toEqual({ version: "?", dashboards: 0, origin: "" });
  expect(testNotice({ ok: false, error: "tls_untrusted" }).key).toBe("grafana.error.tls_untrusted");
  const moved = testNotice({ ok: false, error: "redirected", location: "https://g.noc.local/" });
  expect(moved.key).toBe("grafana.error.redirected");
  expect(moved.vars).toEqual({ location: "https://g.noc.local/" });
  // connected, but browsers won't show Grafana's panels: said, not hidden
  const blocked = testNotice({ ok: true, embedding: "frame_src", origin: "https://g.noc.local" });
  expect(blocked.ok).toBe(false);
  expect(blocked.key).toBe("grafana.test_ok_embed_frame_src");
});
